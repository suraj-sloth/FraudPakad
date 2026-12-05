"""Subscribers, phone parsing, the Telegram bot, and call-me."""
import asyncio
import time

import pytest

import accounts
import config
from conftest import messages


@pytest.mark.parametrize("raw, expected", [
    ("9876543210", "+919876543210"),
    ("98765 43210", "+919876543210"),
    ("098765-43210", "+919876543210"),
    ("919876543210", "+919876543210"),
    ("+91 98765 43210", "+919876543210"),
    ("+1 (737) 221-2163", "+17372212163"),
    ("12345", None),
    ("", None),
    (None, None),
    ("+1234", None),
])
def test_normalize_phone(raw, expected):
    assert accounts.normalize_phone(raw) == expected


def test_recipients_split_victim_and_watchers():
    accounts.upsert_user(1, "Papa", None)
    accounts.set_own_phone(1, "+919876543210")
    accounts.upsert_user(2, "Child", None)
    accounts.add_watch(2, "+919876543210", "Papa")
    accounts.upsert_user(3, "Other", None)
    accounts.add_watch(3, "+911111111111", "Someone else")

    victims, watchers = accounts.recipients("9876543210")  # unnormalised caller still matches
    assert victims == ["1"]
    assert watchers == [("2", "Papa")]


def test_recipients_does_not_double_alert_a_victim_who_also_watches_themselves():
    accounts.upsert_user(1, "Papa", None)
    accounts.set_own_phone(1, "+919876543210")
    accounts.add_watch(1, "+919876543210", "Me")
    victims, watchers = accounts.recipients("+919876543210")
    assert victims == ["1"] and watchers == []


def test_static_fallback_chat_ids(monkeypatch):
    monkeypatch.setattr(config, "VICTIM_CHAT_ID", "900")
    monkeypatch.setattr(config, "RELATIVE_CHAT_IDS", ["901"])
    victims, watchers = accounts.recipients("+919999999999")
    assert victims == ["900"] and watchers == [("901", "Family")]


def test_numbers_of_and_remove_watch():
    accounts.upsert_user(5, "Me", None)
    assert accounts.numbers_of(5) == set()
    accounts.set_own_phone(5, "+919000000001")
    accounts.add_watch(5, "+919000000002", "Mummy")
    accounts.add_watch(5, "+919000000002", "Maa")  # re-adding just relabels
    assert accounts.numbers_of(5) == {"+919000000001", "+919000000002"}
    assert [w["label"] for w in accounts.list_watches(5)] == ["Maa"]
    assert accounts.remove_watch(5, "+919000000002") is True
    assert accounts.remove_watch(5, "+919000000002") is False


# ---------------------------------------------------------------- bot


def update(text=None, chat_id=42, **msg):
    m = {"chat": {"id": chat_id, "type": "private"}, "from": {"id": chat_id, "first_name": "Asha"}, **msg}
    if text is not None:
        m["text"] = text
    return {"message": m}


def test_bot_add_accepts_numbers_with_spaces(sent):
    asyncio.run(accounts.handle_update(update("/add 98765 43210 Papa ji")))
    assert [(w["phone"], w["label"]) for w in accounts.list_watches(42)] == [("+919876543210", "Papa ji")]
    assert "protecting Papa ji" in messages(sent, 42)[-1]


def test_bot_add_rejects_garbage(sent):
    asyncio.run(accounts.handle_update(update("/add papa")))
    assert accounts.list_watches(42) == []
    assert messages(sent, 42)[-1].startswith("Usage")


def test_bot_own_contact_sets_phone_other_contact_adds_watch(sent):
    own = {"phone_number": "919876543210", "user_id": 42}
    asyncio.run(accounts.handle_update(update(contact=own)))
    assert accounts.get_user(42)["phone"] == "+919876543210"

    other = {"phone_number": "+91 90000 00009", "user_id": 77, "first_name": "Mummy"}
    asyncio.run(accounts.handle_update(update(contact=other)))
    assert [(w["phone"], w["label"]) for w in accounts.list_watches(42)] == [("+919000000009", "Mummy")]


def test_bot_ignores_groups(sent):
    upd = update("/start")
    upd["message"]["chat"]["type"] = "group"
    asyncio.run(accounts.handle_update(upd))
    assert sent == []


def test_bot_list_and_remove(sent):
    asyncio.run(accounts.handle_update(update("/add 9000000003 Nani")))
    asyncio.run(accounts.handle_update(update("/list")))
    assert "Nani: +919000000003" in messages(sent, 42)[-1]
    asyncio.run(accounts.handle_update(update("/remove 9000000003")))
    assert messages(sent, 42)[-1] == "Removed +919000000003."


def test_bot_login_link_is_one_time(sent):
    asyncio.run(accounts.handle_update(update("/login")))
    link = messages(sent, 42)[-1].split("\n")[-1]
    assert link.startswith("https://fraud.example/auth/link?t=")
    tok = link.split("t=")[1]
    assert accounts.LOGIN_TOKENS[tok][0] == 42


# ---------------------------------------------------------------- call-me


def test_callme_only_rings_own_or_watched_numbers(monkeypatch):
    rung = []

    async def fake_call(to):
        rung.append(to)
        return True, ""

    monkeypatch.setattr(accounts, "twilio_call", fake_call)
    accounts.upsert_user(7, "Me", None)
    assert "Share your number first" in asyncio.run(accounts.call_me(7))
    assert "only call your own number" in asyncio.run(accounts.call_me(7, "+919111111111"))

    accounts.set_own_phone(7, "+919000000007")
    assert "Calling +919000000007" in asyncio.run(accounts.call_me(7))
    assert "try again in" in asyncio.run(accounts.call_me(7))  # cooldown
    assert rung == ["+919000000007"]


def test_callme_without_twilio_credentials_gives_manual_fallback():
    accounts.upsert_user(8, "Me", None)
    accounts.set_own_phone(8, "+919000000008")
    reply = asyncio.run(accounts.call_me(8))
    assert "Add call" in reply and config.FRAUD_SHIELD_NUMBER in reply
    assert 8 not in accounts.LAST_CALLME  # a failed attempt doesn't start the cooldown


def test_prune_tokens_drops_only_expired():
    now = time.time()
    accounts.LOGIN_TOKENS.update({"old": (1, now - 1), "new": (2, now + 600)})
    accounts.LAST_CALLME.update({1: now - 1000, 2: now})
    accounts.prune_tokens(now)
    assert set(accounts.LOGIN_TOKENS) == {"new"}
    assert set(accounts.LAST_CALLME) == {2}
