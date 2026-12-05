"""HTTP routes: Twilio webhooks, Telegram webhook, login, and who can see which calls."""
import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient

import accounts
import config
import server
from conftest import make_verdict

# No `with` block: skips the lifespan, so nothing tries to reach Telegram at startup.
client = TestClient(server.app, base_url="https://testserver")


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    async def fake(transcript):
        return make_verdict("scam" if "CBI" in transcript else "safe")

    monkeypatch.setattr(server, "verdict_from_sarvam", fake)


def login_as(chat_id) -> TestClient:
    c = TestClient(server.app, base_url="https://testserver")
    c.cookies.set(accounts.COOKIE, accounts.make_session(chat_id))
    return c


# ---------------------------------------------------------------- twilio


def test_voice_inbound_protects_the_caller_and_returns_transcription_twiml():
    r = client.post("/voice", data={"CallSid": "CA1", "From": "+919876543210", "To": "+15550001111"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/xml")
    assert '<Transcription statusCallbackUrl="https://fraud.example/twilio/transcription/tx-secret"' in r.text
    assert server.CALLS["CA1"].caller == "+919876543210"


def test_voice_outbound_callme_protects_the_callee():
    client.post("/voice", data={"CallSid": "CA2", "From": "+15550001111", "To": "9876543210",
                                "Direction": "outbound-api"})
    assert server.CALLS["CA2"].caller == "+919876543210"


def test_transcription_callback_rejects_wrong_secret():
    r = client.post("/twilio/transcription/nope", data={"CallSid": "CA3", "TranscriptionEvent": "transcription-content"})
    assert r.json() == {"ok": False} and "CA3" not in server.CALLS


def test_transcription_callback_keeps_only_final_text():
    client.post("/voice", data={"CallSid": "CA4", "From": "+919876543210"})

    def post(text, final):
        client.post("/twilio/transcription/tx-secret", data={
            "CallSid": "CA4", "TranscriptionEvent": "transcription-content", "Final": final,
            "TranscriptionData": json.dumps({"transcript": text}),
        })

    post("main CBI se bol raha hoon", "false")
    post("main CBI se bol raha hoon", "true")
    post("   ", "true")
    assert server.CALLS["CA4"].segments == ["main CBI se bol raha hoon"]


# ---------------------------------------------------------------- telegram webhook


def test_tg_webhook_requires_secret(sent):
    upd = {"message": {"chat": {"id": 1, "type": "private"}, "from": {"id": 1}, "text": "/start"}}
    assert client.post("/tg/webhook", json=upd).json() == {"ok": False}
    r = client.post("/tg/webhook", json=upd, headers={"x-telegram-bot-api-secret-token": "hook-secret"})
    assert r.json() == {"ok": True}
    assert accounts.get_user(1) is not None  # background task ran


# ---------------------------------------------------------------- login


def test_session_cookie_roundtrip_and_tamper():
    good = accounts.make_session(99)
    c = TestClient(server.app, base_url="https://testserver")
    c.cookies.set(accounts.COOKIE, good)
    assert c.get("/me", follow_redirects=False).status_code == 200

    chat_id, exp, sig = good.split(".")
    for bad in [f"100.{exp}.{sig}", f"{chat_id}.{int(exp) + 1}.{sig}", "garbage", ""]:
        c.cookies.set(accounts.COOKIE, bad)
        assert c.get("/me", follow_redirects=False).status_code in (302, 303, 307)


def test_telegram_login_widget_hash_is_verified():
    data = {"id": "555", "first_name": "Asha", "auth_date": str(int(time.time()))}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hashlib.sha256(config.TELEGRAM_BOT_TOKEN.encode()).digest()
    good = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()

    r = client.get("/auth/telegram", params={**data, "hash": good}, follow_redirects=False)
    assert r.status_code == 303 and accounts.COOKIE in r.headers["set-cookie"]
    assert client.get("/auth/telegram", params={**data, "hash": "0" * 64}).status_code == 400
    stale = {**data, "auth_date": str(int(time.time()) - 2 * 86400)}
    assert client.get("/auth/telegram", params={**stale, "hash": good}).status_code == 400


def test_login_link_works_once():
    tok = accounts.login_link(31).split("t=")[1]
    assert client.get(f"/auth/link?t={tok}", follow_redirects=False).status_code == 303
    assert client.get(f"/auth/link?t={tok}", follow_redirects=False).status_code == 400


def test_dashboard_add_and_remove_number():
    accounts.upsert_user(12, "Me", None)
    c = login_as(12)
    c.post("/me/add", data={"phone": "90000 00012", "label": "Dadi"}, follow_redirects=False)
    assert accounts.numbers_of(12) == {"+919000000012"}
    assert "Dadi" in c.get("/me").text
    c.post("/me/remove", data={"phone": "+919000000012"}, follow_redirects=False)
    assert accounts.numbers_of(12) == set()


# ---------------------------------------------------------------- privacy of calls


def test_calls_are_only_visible_to_the_people_protecting_that_number():
    accounts.upsert_user(20, "Child", None)
    accounts.add_watch(20, "+919876543210", "Papa")
    server.CALLS["CA_PAPA"] = server.Call(sid="CA_PAPA", caller="+919876543210")
    server.CALLS["CA_OTHER"] = server.Call(sid="CA_OTHER", caller="+919111111111")

    assert client.get("/api/calls").json() == []  # anonymous
    assert [c["sid"] for c in login_as(20).get("/api/calls").json()] == ["CA_PAPA"]
    assert {c["sid"] for c in client.get("/api/calls?admin=admin-secret").json()} == {"CA_PAPA", "CA_OTHER"}


def test_simulate_needs_permission_and_returns_verdict(sent):
    body = {"caller": "+919876543210", "transcript": "Main CBI officer hoon\nAbhi paise bhejo"}
    assert client.post("/api/simulate", json=body).status_code == 403

    accounts.upsert_user(21, "Child", None)
    accounts.add_watch(21, "+919876543210", "Papa")
    r = login_as(21).post("/api/simulate", json=body)
    assert r.status_code == 200 and r.json()["risk"] == "scam"
    assert any("FRAUD SHIELD ALERT" in p["text"] for m, p in sent if m == "sendMessage")


def test_landing_page_renders():
    r = client.get("/")
    assert r.status_code == 200 and config.FRAUD_SHIELD_NUMBER in r.text
