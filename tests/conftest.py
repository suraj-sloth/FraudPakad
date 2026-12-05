"""Test setup: fake credentials, a throwaway SQLite DB, and no network.

Telegram, Twilio and the LLM are replaced with in-memory fakes, so the suite runs offline in about a second.
"""
import os
import sys
from pathlib import Path

# config.py reads these at import time; set them before anything imports it.
os.environ.update({
    "TELEGRAM_BOT_TOKEN": "123456:TEST-TOKEN",
    "TELEGRAM_WEBHOOK_SECRET": "hook-secret",
    "TWILIO_CALLBACK_SECRET": "tx-secret",
    "ADMIN_TOKEN": "admin-secret",
    "SARVAM_API_KEY": "test-key",
    "LLM_PROVIDER": "sarvam",
    "STT_PROVIDER": "twilio",
    "PUBLIC_HOST": "fraud.example",
    "FRAUD_SHIELD_NUMBER": "+15550001111",
    "TWILIO_ACCOUNT_SID": "",
    "TWILIO_AUTH_TOKEN": "",
    "TELEGRAM_RELATIVE_CHAT_IDS": "",
    "TELEGRAM_VICTIM_CHAT_ID": "",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

import accounts  # noqa: E402
import config  # noqa: E402
import server  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_state(tmp_path, monkeypatch):
    """Every test gets an empty DB and empty in-memory state."""
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "test.db"))
    accounts.init_db()
    server.CALLS.clear()
    accounts.LOGIN_TOKENS.clear()
    accounts.LAST_CALLME.clear()
    yield
    server.CALLS.clear()


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Capture Telegram API calls instead of sending them. Returns a list of (method, payload)."""
    calls: list[tuple[str, dict]] = []

    async def fake_tg(method, **payload):
        calls.append((method, payload))
        return {"ok": True, "result": {}}

    monkeypatch.setattr(accounts, "tg", fake_tg)
    return calls


def messages(sent, chat_id=None) -> list[str]:
    """Texts of sendMessage calls, optionally only those to one chat."""
    return [
        p["text"] for m, p in sent
        if m == "sendMessage" and (chat_id is None or str(p["chat_id"]) == str(chat_id))
    ]


def make_verdict(risk="scam", roast="Nice try, 'CBI officer' on a WhatsApp call.") -> "server.Verdict":
    return server.Verdict(
        risk=risk,
        scam_type="digital arrest" if risk != "safe" else "",
        red_flags=["claims to be CBI", "asks for money now"] if risk != "safe" else [],
        victim_advice_en="Hang up. Don't pay. Call 1930.",
        victim_advice_hi="फ़ोन काटें। पैसे न दें। 1930 पर कॉल करें।",
        relative_summary="Caller claims to be CBI and demands money.",
        scammer_roast=roast if risk != "safe" else "",
    )
