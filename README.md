# FraudPakad 🛡️

[![tests](https://github.com/suraj-sloth/FraudPakad/actions/workflows/tests.yml/badge.svg)](https://github.com/suraj-sloth/FraudPakad/actions/workflows/tests.yml)

**Scam call? Add us to the call.**

<p align="center"><img src="docs/telegram-alert.png" alt="FraudPakad Telegram bot: onboarding, protecting Papa, then a live scam alert for a UPI refund scam" width="640"></p>
<p align="center"><sub>A real test call: Papa merges FraudPakad in, and his child gets a scam alert on Telegram about a minute later. Phone numbers blurred.</sub></p>

## Why FraudPakad

- **A cloned or morphed voice doesn't help the scammer. We catch the *intent*, not the voice.**
  Deepfake detectors chase audio artifacts, and voice cloning gets better every month. A scam *script* stays the same:
  urgency, fear, secrecy, "pay now". FraudPakad reads what the caller is trying to make you do,
  so a perfect clone of your son's voice asking for an urgent UPI transfer still gets flagged.
- **Nothing to install, built for scared parents.** If you can add a family member to a call, you can use FraudPakad: *Add call → Merge*.
- **Family gets told in real time.** Scammers win by isolating the victim ("don't tell anyone, stay on the line").
  FraudPakad sends the family a Telegram alert *during* the call.
- **Built for India's languages.** Uses **Sarvam AI** (`saaras:v4` speech-to-text for Hindi and code-mixed Hinglish, and
  the `sarvam-105b` LLM as the scam classifier). Live call transcription runs through Twilio's speech engines,
  Deepgram by default with Google speech recognition as a config switch.
- **Self-hosted on a thin client, with very low resource use.** The live demo runs on an old thin client at home,
  next to another web app, exposed through Tailscale Funnel. There's no cloud server, no GPU and no audio processing on the box.
  Twilio handles the call and transcription, and Sarvam handles the LLM.
  FraudPakad itself is one small Python process (FastAPI + SQLite) that only moves text and sends Telegram messages.
  Memory stays flat: ended calls, login tokens and cooldowns are pruned, there's one shared HTTP connection pool,
  and SQLite runs in WAL mode.
  That makes it cheap to run for a whole family, a housing society or an NGO.
- **Next: WhatsApp voice and video calls.** Most "digital arrest" scams now happen on WhatsApp video.
  The same intent engine works on any audio, so the next step is a WhatsApp bridge, plus liveness challenges for video.

---

Scammers in India now pose as police, CBI, banks, couriers, and even your own family, using AI-cloned voices.
They frighten you, keep you on the line, and push you to pay before you can think.

FraudPakad joins the call when you **merge it in**, the same way you'd add a family member.
It listens silently, recognises the scam *script*, and within seconds sends Telegram messages to two people:

- **The person on the call** gets calm advice in Hindi and English: hang up, don't pay, call 1930.
- **Their family** gets an alert: *"Papa is on a likely scam call RIGHT NOW. Call him."*

That second message breaks the isolation scammers depend on ("don't tell anyone, stay on the line").

> Built for the *Fraud Shield: Fighting AI-Powered Scams* hackathon.
> Live demo: `https://sloththin2.tail787363.ts.net:8443` · Telegram bot: [@FraudPakadBot](https://t.me/FraudPakadBot)

---

## How someone uses it

1. A suspicious call comes in: "digital arrest", a fake CBI officer, a seized parcel, KYC, a "wrong UPI transfer".
2. They add FraudPakad to the call in one of two ways:
   - **They dial us:** tap **Add call**, dial the FraudPakad number, tap **Merge**.
   - **We call them:** tap **📞 Call me now** in the Telegram bot (or send `/callme`), answer, tap **Merge**.
3. They keep talking. FraudPakad transcribes the call live and an LLM reviews the conversation every few seconds:
   - **🟡 Suspicious:** the family gets a heads-up.
   - **🔴 Scam:** the family gets a full alert with the red flags, plus a one-line roast of the scammer's script.
     The person on the call gets a calm "hang up now" message.
   - **Call ends:** the family gets a summary, plus a reminder to call **1930** if money was sent.

## Protecting a parent (2 minutes)

1. Open [@FraudPakadBot](https://t.me/FraudPakadBot), tap **Start**, then **📱 Share my number**.
2. Add a parent with `/add 98765 43210 Papa`, or send their contact card. You can also do this on the website dashboard after **Log in with Telegram**.
3. Save the FraudPakad number in the parent's phone as "FraudPakad" and show them: *Add call → FraudPakad → Merge*.

Bot commands: `/start`, `/add`, `/list`, `/remove`, `/callme`, `/login`, `/help`.

### A real test call

The family member subscribes to "Papa" in the bot. Papa then merges FraudPakad into a call where the caller runs a
"wrong UPI transfer, please return" script. About a minute into the call, the family member gets the alert shown
in the screenshot at the top of this page.

---

## Architecture

```
 Victim's phone ──Add call + Merge──► Twilio number ──POST /voice──► FraudPakad (FastAPI)
        ▲                                   │
        │                     <Start><Transcription>   (trial accounts)
        │                     <Start><Stream> audio    (paid accounts → Sarvam STT)
        │                                   ▼
        │                  live transcript ─► rolling window ─► LLM verdict every ~8 s
        │                                        (Sarvam sarvam-105b, or Claude)
        │                                   ▼
        └──── Telegram alerts ◄── route by caller number ◄── SQLite: users + watched numbers
                (victim + family)
```

| Piece | Where | Notes |
|---|---|---|
| Call intake | `server.py` `/voice` | Handles both directions: the user dialled us (`From` = user), or we called them (`To` = user). |
| Live transcript | `server.py` `/twilio/transcription/{secret}` | Twilio `<Transcription>` callbacks (Deepgram `nova-3`, `multi` for Hindi plus English). Works on Twilio **trial** accounts, which block `<Stream>`. |
| Raw-audio STT (optional) | `server.py` `/media` | `<Stream>` of μ-law 8 kHz audio sent to **Sarvam `saaras:v4` realtime** or Deepgram. Needs an upgraded Twilio account. |
| Scam classifier | `server.py` `classify()` | Structured JSON verdict: `risk`, `scam_type`, `red_flags`, advice in Hindi and English, family summary, `scammer_roast`. The verdict never steps down: calm lines later in the call don't undo earlier red flags. |
| Accounts and bot | `accounts.py` | Telegram webhook bot, contact sharing, `/add` of parents, `/callme` (Twilio outbound call), website login (Login Widget or one-time bot link), dashboard. |
| Settings | `config.py`, `.env.example` | Every provider can be switched in `.env`. |

### Why script analysis instead of only deepfake detection

Deepfake *audio* detectors are fragile over phone codecs and fall behind each new voice generator.
Scam *scripts* barely change: an authority claim, then a threat, then secrecy, then a demand for money, an OTP or remote access.
FraudPakad catches the script, so it still works when the cloned voice is perfect.
Deepfake liveness challenges and DSP voice-clone signals are on the roadmap as extra signals.

---

## Running it

Requires Python 3.10+.

```bash
uv venv -p 3.11 .venv && VIRTUAL_ENV=.venv uv pip install -r requirements.txt   # or: python -m venv .venv && pip install -r requirements.txt
cp .env.example .env    # fill it in (see below)
.venv/bin/uvicorn server:app --host 127.0.0.1 --port 8001 --proxy-headers
```

Expose the server over public HTTPS so Twilio and Telegram can reach it. We use Tailscale Funnel. Telegram webhooks accept ports 443, 80, 88 and 8443.

```bash
sudo tailscale funnel --bg --https=8443 http://127.0.0.1:8001
```

### `.env`

| Variable | What |
|---|---|
| `PUBLIC_HOST` | Public host and port, e.g. `myhost.tailnet.ts.net:8443` |
| `FRAUD_SHIELD_NUMBER` | The Twilio number users merge in |
| `STT_PROVIDER` | `twilio` (trial-friendly), `sarvam` or `deepgram` |
| `LLM_PROVIDER` | `sarvam` (default, `sarvam-105b`) or `claude` |
| `SARVAM_API_KEY` | Sarvam speech-to-text and LLM |
| `TELEGRAM_BOT_TOKEN` | From @BotFather. The webhook is registered automatically at startup. |
| `TELEGRAM_WEBHOOK_SECRET`, `TWILIO_CALLBACK_SECRET`, `ADMIN_TOKEN` | Random strings |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | Only needed for `/callme` |
| `ANTHROPIC_API_KEY`, `CLAUDE_MODEL` | Only needed if `LLM_PROVIDER=claude` |

### Twilio

- **Paid account:** set your number's *A call comes in* webhook to `https://PUBLIC_HOST/voice` (HTTP POST).
- **Trial account:** go to *Try out Voice → Receive a call*, pick your verified number as **From**, choose **Custom**, and set the TwiML URL to `https://PUBLIC_HOST/voice`.
  Only verified numbers can call a trial number (up to 5), and each call is capped at 10 minutes.
- For the one-click **Log in with Telegram** widget, set BotFather `/setdomain` to your host.

### Testing without a phone

```bash
curl -X POST https://PUBLIC_HOST/api/simulate?admin=$ADMIN_TOKEN -H 'Content-Type: application/json' \
  -d '{"caller":"+919876543210","transcript":"Main CBI officer bol raha hoon. Aap digital arrest mein ho, kisi ko mat batana, 50,000 transfer karo."}'
```

To see every call live, open `/live?admin=$ADMIN_TOKEN`. Logged-in users see only the calls of numbers they protect.

### Automated tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest -q tests
```

The tests run offline in under a second: Telegram, Twilio and the LLM are replaced with fakes, and each test gets a fresh SQLite DB. They cover:

- **Detection:** escalation from 🟡 to 🚨 with exactly one alert per level, the verdict never downgrading,
  safe calls sending nothing, retry after an LLM failure, the 60-line context window, and the end-of-call summary
  (including when the 15-minute safety net ends the call).
- **Privacy:** anonymous users see no calls, a family member sees only the numbers they protect, and `/api/simulate` refuses other numbers.
- **Auth:** tampered or expired session cookies are rejected, the Telegram Login Widget hash is checked, and login links work once.
- **Bot:** `/add` with spaced numbers, own versus family contact cards, `/list`, `/remove`, groups ignored, the webhook secret, and call-me limited to your own or watched numbers with a cooldown.
- **Twilio:** inbound versus call-me direction, the callback secret, and only final transcript text being kept.
- **Accessibility:** WCAG AA colour contrast for every button and badge, labelled form fields, `lang` set on the page and `lang="hi"` on Hindi text,
  one `<h1>` with no skipped heading levels, landmarks, valid lists, a titled Telegram login frame, and `/live` updates announced politely without re-rendering every second.

The tests run on every push (GitHub Actions badge at the top of this page).

---

## Roadmap

- **WhatsApp voice and video calls.** Add FraudPakad as a participant in a WhatsApp group call. Most "digital arrest" scams happen on WhatsApp video with a fake police-station backdrop.
- **Deepfake liveness challenges.** Prompt the user to ask the caller to turn their head sideways, wave a hand in front of their face, or hum low to high. Real-time face swaps and voice clones fail at exactly these.
- **An Indian number** from a TRAI-compliant provider, so merging FraudPakad in is a local call, not an international (ISD) one.
- **22 Indian languages** through Sarvam's Indic speech models.
- **DSP voice-clone signals:** pitch and formant smearing, vocoder artifacts, missing breath noise.
- **One-tap reporting** to Sanchar Saathi (Chakshu) and cybercrime.gov.in, prefilled from the call summary.
- **Family-group alerts** with a "who's calling Papa?" button.
- **An Android "Shield this call" button** that merges FraudPakad automatically.

## Privacy

FraudPakad only listens when the user merges it into a call.
Transcripts live in memory for the duration of the call and aren't stored.
We store only Telegram chat IDs and the phone numbers each user chooses to protect.

## If you've already been scammed

Call **1930** (National Cyber Crime Helpline) immediately, or report at [cybercrime.gov.in](https://cybercrime.gov.in). The first hour matters most.

---

Planning notes from the hackathon are in `plan.md`.
