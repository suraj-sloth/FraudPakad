"""Fraud Shield: merge-call scam detector.

Flow:
  User merges the Fraud Shield (Twilio) number into a suspicious call
  -> Twilio POST /voice -> TwiML <Start><Stream> -> wss://PUBLIC_HOST/media
  -> μ-law 8 kHz audio forwarded to live STT (Sarvam saaras:v4, or Deepgram)
  -> rolling transcript classified by an LLM (Sarvam sarvam-105b, or Claude) every few seconds
  -> Telegram alerts: calm advice to the caller's own account, family alert to everyone watching that number
  -> website: landing page, Telegram login, manage numbers (accounts.py); live view at /live

Run:  uvicorn server:app --host 127.0.0.1 --port 8001
"""
import asyncio
import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Literal
from xml.sax.saxutils import quoteattr

import anthropic
import httpx
import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("fraud-shield")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its request log would print the bot token

import accounts  # noqa: E402
import config  # noqa: E402
from config import (  # noqa: E402
    CLASSIFY_EVERY_SEC, CLAUDE_MODEL, DEEPGRAM_API_KEY, DEEPGRAM_DIARIZE, DEEPGRAM_LANGUAGE, DEEPGRAM_MODEL,
    LLM_PROVIDER, PUBLIC_HOST, SARVAM_API_KEY, SARVAM_LANGUAGE, SARVAM_LLM_MODEL, SARVAM_MODE, STT_PROVIDER,
)
from accounts import tg_send  # noqa: E402

claude = anthropic.AsyncAnthropic() if LLM_PROVIDER == "claude" else None
http = accounts.http  # one shared connection pool for Telegram, Twilio and Sarvam


@asynccontextmanager
async def lifespan(app: FastAPI):
    accounts.init_db()
    await accounts.setup_telegram()
    yield


app = FastAPI(lifespan=lifespan)
app.include_router(accounts.router)

RISK_RANK = {"none": 0, "safe": 0, "suspicious": 1, "scam": 2}


# ---------------------------------------------------------------- state

class Verdict(BaseModel):
    risk: Literal["safe", "suspicious", "scam"]
    scam_type: str
    red_flags: list[str]
    victim_advice_en: str
    victim_advice_hi: str
    relative_summary: str
    scammer_roast: str


@dataclass
class Call:
    sid: str
    caller: str
    started: float = field(default_factory=time.time)
    segments: list[str] = field(default_factory=list)
    verdict: Verdict | None = None
    alerted: str = "none"  # highest risk level already alerted on
    status: str = "live"
    classified_upto: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    loop_task: asyncio.Task | None = None


CALLS: dict[str, Call] = {}
KEEP_ENDED_SEC = 3600  # ended calls stay visible on /live for an hour
MAX_CALLS = 200  # hard cap so memory stays flat on a small box


def prune_calls(now: float | None = None) -> None:
    """Forget old ended calls; keeps memory bounded however long the server runs."""
    now = now or time.time()
    for sid in [s for s, c in CALLS.items() if c.status == "ended" and now - c.started > KEEP_ENDED_SEC]:
        del CALLS[sid]
    if len(CALLS) > MAX_CALLS:
        ended = sorted((c for c in CALLS.values() if c.status == "ended"), key=lambda c: c.started)
        for c in ended[: len(CALLS) - MAX_CALLS]:
            del CALLS[c.sid]


# ---------------------------------------------------------------- classifier

SYSTEM_PROMPT = """You are Fraud Shield, a real-time scam detector for phone calls in India.
You receive a live, partial, machine transcript (may mix Hindi, English and Hinglish; may have
STT errors; speakers may be labelled S0/S1). One party is our user (possibly elderly, scared);
the other is an unknown caller. Decide whether the CALLER is running a scam.

Strong scam signals (common Indian patterns):
- "Digital arrest": caller claims to be CBI, ED, police, customs, Narcotics, TRAI, RBI, a judge;
  says Aadhaar/SIM/parcel is linked to crime or money laundering; threatens arrest; demands the
  victim stay on call/video and not tell anyone. Real agencies NEVER arrest or interrogate over calls.
- FedEx/courier parcel with drugs/passports; TRAI/DoT "your SIM will be blocked"; electricity
  disconnection tonight; KYC/PAN update; bank account frozen; "wrong UPI transfer, please return".
- Family emergency / voice-clone: "it's me, I'm in trouble/accident/arrested, send money, don't tell".
- Investment/task scams, lottery, refunds, customs duty on gifts.
- Any request to: transfer money ("for verification", "safe RBI account"), share OTP/PIN/CVV,
  install AnyDesk/TeamViewer/QuickSupport/APK, share screen, scan a QR to "receive" money.
- Pressure tactics: urgency, fear, secrecy, isolation, authority, refusing to let them hang up.

Rules:
- "scam": clear scam script or any request for money/OTP/remote access with pressure.
- "suspicious": some signals but not yet conclusive (e.g. authority claim + urgency, no ask yet).
- "safe": ordinary conversation, or too little content to judge.
- Judge the WHOLE conversation so far, not just the latest lines. Calm small talk after a money
  request or threat does not make the call safe.
- Be decisive once signals appear; a false alarm costs a phone call, a miss costs life savings.
- victim_advice_*: ONE or two short, calm sentences a scared person can act on immediately
  (e.g. hang up, don't pay, call back on the official number, call 1930). No jargon.
- relative_summary: one sentence telling a family member what is happening and what the caller wants.
- scam_type: short label like "Digital arrest (fake CBI)" or "None".
- scammer_roast: if risk is suspicious/scam, ONE short, witty Hinglish line roasting the SCAMMER's script
  (e.g. "CBI officer jo UPI pe bail leta hai? Bhai, script toh update kar le 😂"). Mock the scammer, NEVER the
  victim or family; no slurs, no profanity, nothing about religion/caste/region. If safe, return ""."""


def _strict_schema(schema: dict) -> dict:
    schema = dict(schema)
    schema["additionalProperties"] = False
    schema["required"] = list(schema["properties"])
    return schema


VERDICT_SCHEMA = _strict_schema(Verdict.model_json_schema())


async def verdict_from_claude(transcript: str) -> Verdict | None:
    try:
        resp = await claude.messages.parse(
            model=CLAUDE_MODEL,
            max_tokens=2048,
            output_config={"effort": "low"},
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"Live transcript so far:\n\n{transcript}"}],
            output_format=Verdict,
        )
    except anthropic.APIError as e:
        log.error("claude error: %s", e)
        return None
    if resp.stop_reason == "refusal":
        log.warning("claude refused")
        return None
    return resp.parsed_output


async def verdict_from_sarvam(transcript: str) -> Verdict | None:
    try:
        r = await http.post(
            "https://api.sarvam.ai/v1/chat/completions",
            headers={"api-subscription-key": SARVAM_API_KEY},
            json={
                "model": SARVAM_LLM_MODEL,
                "max_tokens": 8000,  # reasoning tokens count against this
                "reasoning_effort": "low",
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": f"Live transcript so far:\n\n{transcript}"},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "verdict", "strict": True, "schema": VERDICT_SCHEMA},
                },
            },
            timeout=30,
        )
    except httpx.HTTPError as e:
        log.error("sarvam llm error: %s", e)
        return None
    if r.status_code != 200:
        log.error("sarvam llm %s: %s", r.status_code, r.text[:500])
        return None
    choice = r.json()["choices"][0]
    content = choice["message"].get("content")
    if not content:
        log.warning("sarvam llm empty content (finish_reason=%s)", choice.get("finish_reason"))
        return None
    try:
        return Verdict.model_validate_json(content)
    except ValueError as e:
        log.error("sarvam llm bad json: %s | %s", e, content[:300])
        return None


async def classify(call: Call) -> None:
    async with call.lock:
        if len(call.segments) <= call.classified_upto:
            return
        upto = len(call.segments)
        transcript = "\n".join(call.segments[-60:])
        get = verdict_from_sarvam if LLM_PROVIDER == "sarvam" else verdict_from_claude
        verdict = await get(transcript)
        if verdict is None:
            return
        call.classified_upto = upto
        if call.verdict is None or RISK_RANK[verdict.risk] >= RISK_RANK[call.verdict.risk]:
            call.verdict = verdict  # never downgrade: calm later lines don't undo earlier red flags
        verdict = call.verdict
        log.info("[%s] verdict %s: %s", call.sid[-6:], verdict.risk, verdict.scam_type)
        await maybe_alert(call)


async def classifier_loop(call: Call) -> None:
    while call.status == "live":
        await asyncio.sleep(CLASSIFY_EVERY_SEC)
        await classify(call)
        if time.time() - call.started > 15 * 60:  # safety net if we never hear the call end
            await end_call(call)


# ---------------------------------------------------------------- telegram

async def maybe_alert(call: Call) -> None:
    v = call.verdict
    if v is None or RISK_RANK[v.risk] <= RISK_RANK[call.alerted]:
        return
    call.alerted = v.risk
    victims, watchers = accounts.recipients(call.caller)
    flags = "\n".join(f"• {f}" for f in v.red_flags[:5])
    jobs = []
    if v.risk == "suspicious":
        for chat_id, label in watchers:
            jobs.append(tg_send(chat_id, (
                f"🟡 Fraud Shield heads-up\n\n"
                f"{label} ({call.caller}) is on a call with some warning signs.\n"
                f"{v.relative_summary}\n\n"
                f"Red flags:\n{flags or '• (still listening)'}\n\n"
                + (f"🔥 {v.scammer_roast}\n\n" if v.scammer_roast else "")
                + 
                f"We're still listening and will alert you if it turns into a scam. "
                f"You may want to call {label} now."
            )))
    if v.risk == "scam":
        for chat_id, label in watchers:
            jobs.append(tg_send(chat_id, (
                f"🚨 FRAUD SHIELD ALERT\n\n"
                f"{label} ({call.caller}) is on a likely SCAM call RIGHT NOW.\n"
                f"Type: {v.scam_type}\n\n{v.relative_summary}\n\n"
                f"Red flags:\n{flags}\n\n"
                + (f"🔥 Roast: {v.scammer_roast}\n\n" if v.scammer_roast else "")
                + f"👉 Call {label} now on {call.caller} and ask them to hang up. Do not let them pay or share OTP.\n"
                f"Report: 1930 / cybercrime.gov.in"
            )))
    icon = "🔴" if v.risk == "scam" else "🟡"
    for chat_id in victims:
        roast = f"\n\n🔥 {v.scammer_roast}" if v.scammer_roast and v.risk == "scam" else ""
        jobs.append(tg_send(chat_id, f"{icon} {v.victim_advice_hi}\n\n{v.victim_advice_en}{roast}"))
    log.info("[%s] alerting %d victim(s), %d watcher(s)", call.sid[-6:], len(victims), len(watchers))
    await asyncio.gather(*jobs)


async def notify_listening(call: Call) -> None:
    victims, _ = accounts.recipients(call.caller)
    await asyncio.gather(*(
        tg_send(cid, "🛡️ Fraud Shield is listening to your call. Keep talking normally. "
                     "Don't share OTP or send money.\nफ्रॉड शील्ड आपकी कॉल सुन रहा है। OTP या पैसे न दें।")
        for cid in victims
    ))


async def send_call_summary(call: Call) -> None:
    if RISK_RANK[call.alerted] < RISK_RANK["scam"] or call.verdict is None:
        return
    _, watchers = accounts.recipients(call.caller)
    mins = (time.time() - call.started) / 60
    await asyncio.gather(*(
        tg_send(chat_id, (
            f"ℹ️ Fraud Shield: {label}'s call ended after {mins:.1f} min.\n"
            f"Final verdict: {call.verdict.risk.upper()}: {call.verdict.scam_type}.\n"
            f"Please check on them. If money was sent, call 1930 immediately (the first hour matters)."
        ))
        for chat_id, label in watchers
    ))


# ---------------------------------------------------------------- twilio

def start_call(sid: str, raw_caller: str) -> Call:
    call = CALLS.get(sid)
    if call is None:
        prune_calls()
        call = Call(sid=sid, caller=accounts.normalize_phone(raw_caller) or raw_caller)
        CALLS[sid] = call
        call.loop_task = asyncio.create_task(classifier_loop(call))
        asyncio.create_task(notify_listening(call))
    return call


async def end_call(call: Call) -> None:
    if call.status == "ended":
        return
    call.status = "ended"
    # The 15-min safety net calls us from inside the loop task; cancelling it would kill this very coroutine.
    if call.loop_task and call.loop_task is not asyncio.current_task():
        call.loop_task.cancel()
    await classify(call)
    await send_call_summary(call)
    log.info("call %s ended", call.sid)


@app.api_route("/voice", methods=["GET", "POST"])
async def voice(request: Request) -> Response:
    form = dict(await request.form()) if request.method == "POST" else dict(request.query_params)
    # Inbound: the user dialled us (From = user). Outbound ("Start a call"): we rang the user (To = user).
    outbound = str(form.get("Direction", "")).startswith("outbound")
    caller = str(form.get("To" if outbound else "From", "unknown"))
    sid = str(form.get("CallSid", f"CA{int(time.time())}"))
    host = PUBLIC_HOST or request.headers.get("host", "")
    log.info("incoming call %s from %s (%s)", sid, caller, STT_PROVIDER)
    if STT_PROVIDER == "twilio":
        start_call(sid, caller)
        cb = f"https://{host}/twilio/transcription/{config.TWILIO_CALLBACK_SECRET}"
        twiml = (
            '<?xml version="1.0" encoding="UTF-8"?><Response><Start>'
            f'<Transcription statusCallbackUrl={quoteattr(cb)} track="inbound_track" partialResults="false" '
            f'transcriptionEngine={quoteattr(config.TWILIO_TX_ENGINE)} speechModel={quoteattr(config.TWILIO_TX_MODEL)} '
            f'languageCode={quoteattr(config.TWILIO_TX_LANGUAGE)} />'
            "</Start>"
            '<Pause length="600"/></Response>'
        )
        return Response(content=twiml, media_type="text/xml")
    twiml = (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Start>'
        f'<Stream url={quoteattr(f"wss://{host}/media")}>'
        f'<Parameter name="caller" value={quoteattr(caller)}/>'
        "</Stream></Start>"
        '<Pause length="600"/></Response>'
    )
    return Response(content=twiml, media_type="text/xml")


@app.post("/twilio/transcription/{secret}")
async def twilio_transcription(secret: str, request: Request) -> dict:
    """Twilio <Transcription> callbacks: transcription-started / -content / -stopped / -error."""
    if secret != config.TWILIO_CALLBACK_SECRET:
        return {"ok": False}
    if "json" in request.headers.get("content-type", ""):
        data = await request.json()
    else:
        data = dict(await request.form())
    event = data.get("TranscriptionEvent")
    sid = str(data.get("CallSid", ""))
    call = CALLS.get(sid) or start_call(sid, "unknown")
    if event == "transcription-content" and str(data.get("Final", "true")).lower() == "true":
        try:
            text = json.loads(data.get("TranscriptionData") or "{}").get("transcript", "").strip()
        except ValueError:
            text = ""
        if text:
            call.segments.append(text)
            log.info("[%s] %s", sid[-6:], text)
    elif event == "transcription-stopped":
        asyncio.create_task(end_call(call))
    elif event == "transcription-error":
        log.error("[%s] twilio transcription error %s: %s", sid[-6:],
                  data.get("TranscriptionErrorCode"), data.get("TranscriptionError"))
    elif event == "transcription-started":
        log.info("[%s] twilio transcription started (%s, %s)", sid[-6:],
                 data.get("TranscriptionEngine"), data.get("LanguageCode"))
    return {"ok": True}


class STT:
    """One live speech-to-text session. Fed Twilio's base64 μ-law 8 kHz frames."""

    name = "stt"

    def __init__(self, call: Call):
        self.call = call
        self.ws = None
        self.reader: asyncio.Task | None = None
        self.dead = False

    async def start(self) -> None:
        self.ws = await websockets.connect(self.url(), additional_headers=self.headers())
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                for line in self.parse(json.loads(raw)):
                    self.call.segments.append(line)
                    log.info("[%s] %s", self.call.sid[-6:], line)
        except websockets.ConnectionClosed as e:
            if e.rcvd and e.rcvd.code != 1000:
                log.error("%s closed: %s %s", self.name, e.rcvd.code, e.rcvd.reason)
        finally:
            self.dead = True

    async def feed(self, b64_payload: str) -> None:
        if self.dead:
            return
        try:
            await self.send_audio(b64_payload)
        except websockets.ConnectionClosed:
            self.dead = True

    async def finish(self) -> None:
        if self.ws is None:
            return
        try:
            await self.send_end()
            if self.reader:
                await asyncio.wait_for(self.reader, timeout=5)
        except Exception:
            pass
        await self.ws.close()


class SarvamSTT(STT):
    """Sarvam realtime STT (saaras:v4). Accepts μ-law 8 kHz directly; no diarization."""

    name = "sarvam"

    def __init__(self, call: Call):
        super().__init__(call)
        self.buf: list[bytes] = []

    def url(self) -> str:
        return (
            "wss://api.sarvam.ai/speech-to-text-realtime/ws"
            f"?language_code={SARVAM_LANGUAGE}&model=saaras:v4&mode={SARVAM_MODE}"
            "&encoding=mulaw&sample_rate=8000&stream_type=simulated"
        )

    def headers(self) -> dict:
        return {"Api-Subscription-Key": SARVAM_API_KEY}

    def parse(self, data: dict) -> list[str]:
        ev = data.get("event")
        if ev == "transcript.final" and data.get("text", "").strip():
            return [data["text"].strip()]
        if ev == "error":
            log.error("sarvam error %s (fatal=%s): %s", data.get("code"), data.get("is_fatal"), data.get("message"))
        return []

    async def send_audio(self, b64_payload: str) -> None:
        # Twilio sends 20 ms frames; batch to ~100 ms per message
        self.buf.append(base64.b64decode(b64_payload))
        if len(self.buf) >= 5:
            await self._flush()

    async def _flush(self) -> None:
        if self.buf:
            chunk, self.buf = b"".join(self.buf), []
            await self.ws.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(chunk).decode()}))

    async def send_end(self) -> None:
        await self._flush()
        await self.ws.send(json.dumps({"event": "end"}))


class DeepgramSTT(STT):
    """Deepgram live STT. Accepts μ-law 8 kHz directly; diarizes speakers as S0/S1."""

    name = "deepgram"

    def url(self) -> str:
        return (
            "wss://api.deepgram.com/v1/listen"
            f"?model={DEEPGRAM_MODEL}&language={DEEPGRAM_LANGUAGE}"
            "&encoding=mulaw&sample_rate=8000&channels=1"
            f"&punctuate=true&smart_format=true&diarize={DEEPGRAM_DIARIZE}&endpointing=300"
        )

    def headers(self) -> dict:
        return {"Authorization": f"Token {DEEPGRAM_API_KEY}"}

    def parse(self, data: dict) -> list[str]:
        if data.get("type") != "Results" or not data.get("is_final"):
            return []
        alt = data["channel"]["alternatives"][0]
        if not alt.get("transcript", "").strip():
            return []
        lines, cur_spk, cur = [], None, []
        for w in alt.get("words", []):
            spk = w.get("speaker")
            if spk != cur_spk and cur:
                lines.append(f"S{cur_spk}: {' '.join(cur)}" if cur_spk is not None else " ".join(cur))
                cur = []
            cur_spk = spk
            cur.append(w.get("punctuated_word") or w.get("word", ""))
        if cur:
            lines.append(f"S{cur_spk}: {' '.join(cur)}" if cur_spk is not None else " ".join(cur))
        return lines or [alt["transcript"]]

    async def send_audio(self, b64_payload: str) -> None:
        await self.ws.send(base64.b64decode(b64_payload))

    async def send_end(self) -> None:
        await self.ws.send(json.dumps({"type": "CloseStream"}))


STT_CLASSES = {"sarvam": SarvamSTT, "deepgram": DeepgramSTT}


@app.websocket("/media")
async def media(ws: WebSocket) -> None:
    await ws.accept()
    call: Call | None = None
    stt: STT | None = None
    loop_task = None
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            event = msg.get("event")
            if event == "start":
                start = msg["start"]
                raw_caller = start.get("customParameters", {}).get("caller", "unknown")
                call = Call(sid=start["callSid"], caller=accounts.normalize_phone(raw_caller) or raw_caller)
                CALLS[call.sid] = call
                log.info("stream started for %s (%s) via %s", call.sid, call.caller, STT_PROVIDER)
                loop_task = asyncio.create_task(classifier_loop(call))
                asyncio.create_task(notify_listening(call))
                stt = STT_CLASSES[STT_PROVIDER](call)
                try:
                    await stt.start()
                except Exception as e:  # keep the call alive even if STT fails
                    log.error("%s connect failed: %s", STT_PROVIDER, e)
                    stt = None
            elif event == "media" and stt is not None:
                await stt.feed(msg["media"]["payload"])
            elif event == "stop":
                break
    except WebSocketDisconnect:
        pass
    finally:
        if stt is not None:
            await stt.finish()
        if call:
            call.status = "ended"
            if loop_task:
                loop_task.cancel()
            await classify(call)
            await send_call_summary(call)
            log.info("call %s ended", call.sid)


# ---------------------------------------------------------------- testing + live view


def visible_numbers(request: Request) -> set[str] | None:
    """None = admin (sees everything); otherwise the numbers this logged-in user may see."""
    if config.ADMIN_TOKEN and request.query_params.get("admin") == config.ADMIN_TOKEN:
        return None
    chat_id = accounts.session_user(request)
    return accounts.numbers_of(chat_id) if chat_id else set()


@app.post("/api/simulate")
async def simulate(request: Request) -> Response:
    """Test classifier + alerts without a phone.
    POST {"caller": "+91...", "transcript": "..."}  (admin token, or logged in and caller is one of your numbers)"""
    body = await request.json()
    allowed = visible_numbers(request)
    caller = accounts.normalize_phone(body.get("caller", "")) or ""
    if allowed is not None and caller not in allowed:
        return Response('{"error":"log in, and use one of your own or watched numbers as caller"}', 403,
                        media_type="application/json")
    prune_calls()
    call = Call(sid=f"SIM{time.time_ns()}", caller=caller)
    call.segments = [l for l in body["transcript"].splitlines() if l.strip()]
    CALLS[call.sid] = call
    await classify(call)
    call.status = "ended"
    data = call.verdict.model_dump() if call.verdict else {"error": "no verdict"}
    return Response(json.dumps(data, ensure_ascii=False), media_type="application/json")


@app.get("/api/calls")
async def api_calls(request: Request) -> list[dict]:
    allowed = visible_numbers(request)
    out = []
    for c in sorted(CALLS.values(), key=lambda c: c.started, reverse=True):
        if allowed is not None and c.caller not in allowed:
            continue
        out.append({
            "sid": c.sid, "caller": c.caller, "status": c.status,
            "seconds": int(time.time() - c.started),
            "verdict": c.verdict.model_dump() if c.verdict else None,
            "alerted": c.alerted, "transcript": c.segments[-15:],
        })
        if len(out) >= 10:
            break
    return out


LIVE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark">
<title>FraudPakad · Live calls</title>
<style>
body{font-family:system-ui,sans-serif;background:#0f1115;color:#e8e8e8;margin:0;padding:24px}
h1{margin:0;font-size:22px}h2{font-size:17px;margin:12px 0 4px}header{display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:16px}
.card{background:#191c22;border-radius:14px;padding:18px;margin-bottom:16px}
.risk{display:inline-block;padding:6px 14px;border-radius:999px;font-weight:700;font-size:20px;color:#fff}
.safe{background:#1f7a3f}.suspicious{background:#e0a82e;color:#1a1300}.scam{background:#c0262d}.pending{background:#444}
.meta{color:#aab3bf;font-size:14px;margin:8px 0}.flags li{margin:4px 0}
a{color:#7cc4ff;text-decoration:underline;display:inline-block;padding:10px 4px}
:focus-visible{outline:3px solid #ffd166;outline-offset:3px;border-radius:6px}
.tx{font-family:ui-monospace,monospace;font-size:13px;color:#bbb;white-space:pre-wrap;margin-top:10px}
.advice{font-size:18px;margin-top:10px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
</style></head><body>
<header><h1><span aria-hidden="true">🛡️</span> FraudPakad · live calls</h1><nav aria-label="Account"><a href="/me">My numbers</a></nav></header>
<main id="calls" aria-busy="false"><p>Waiting for calls…</p></main>
<div id="announce" class="sr" role="status" aria-live="polite"></div>
<script>
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
let last='', risks={};
async function tick(){
  let calls;
  try{calls=await (await fetch('/api/calls'+location.search)).json();}catch(e){return;}
  if(!calls.length) return;
  // Re-render only when something other than the seconds counter changed, so screen readers aren't flooded
  const key=JSON.stringify(calls.map(c=>[c.sid,c.status,c.verdict,c.alerted,c.transcript]));
  const news=[];
  for(const c of calls){const r=c.verdict?c.verdict.risk:'pending';
    if(risks[c.sid]&&risks[c.sid]!==r) news.push(`Call from ${c.caller} is now ${r}`); risks[c.sid]=r;}
  if(news.length) document.getElementById('announce').textContent=news.join('. ');
  if(key===last){
    calls.forEach(c=>{const el=document.getElementById('t-'+c.sid); if(el) el.textContent=c.seconds+'s';});
    return;
  }
  last=key;
  document.getElementById('calls').innerHTML=calls.map(c=>{
    const v=c.verdict, r=v?v.risk:'pending';
    return `<article class="card" aria-labelledby="h-${esc(c.sid)}"><h2 id="h-${esc(c.sid)}">Call from ${esc(c.caller)}</h2>
      <span class="risk ${r}">${r.toUpperCase()}</span>
      <div class="meta">${esc(c.status)} · <span id="t-${esc(c.sid)}">${c.seconds}s</span> · alerted: ${esc(c.alerted)}</div>
      ${v?`<div><b>${esc(v.scam_type)}</b></div><ul class="flags" aria-label="Red flags">${v.red_flags.map(f=>`<li>${esc(f)}</li>`).join('')}</ul>
      <div class="advice"><span lang="hi">${esc(v.victim_advice_hi)}</span><br>${esc(v.victim_advice_en)}</div>
      ${v.scammer_roast?`<div class="advice"><span aria-hidden="true">🔥</span> ${esc(v.scammer_roast)}</div>`:''}`:''}
      <details open><summary>Transcript</summary><div class="tx">${c.transcript.map(esc).join('\\n')}</div></details></article>`}).join('');
}
setInterval(tick,1000);tick();
</script></body></html>"""


@app.get("/live", response_class=HTMLResponse)
async def live(request: Request) -> Response:
    if visible_numbers(request) == set():
        return RedirectResponse("/", status_code=303)
    return HTMLResponse(LIVE)
