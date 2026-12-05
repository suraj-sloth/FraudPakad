"""Classifier state machine and alerts: escalation, never downgrading, one alert per level, call lifecycle."""
import asyncio
import time

import pytest

import accounts
import server
from conftest import make_verdict, messages

PAPA = "+919876543210"


@pytest.fixture
def family():
    """Papa (chat 1) protects himself; his child (chat 2) watches Papa."""
    accounts.upsert_user(1, "Papa", None)
    accounts.set_own_phone(1, PAPA)
    accounts.upsert_user(2, "Child", None)
    accounts.add_watch(2, PAPA, "Papa")


@pytest.fixture
def llm(monkeypatch):
    """Scripted LLM: each classify() pops the next verdict. Records the transcripts it was shown."""
    script: list = []
    seen: list[str] = []

    async def fake(transcript):
        seen.append(transcript)
        return script.pop(0) if script else None

    monkeypatch.setattr(server, "verdict_from_sarvam", fake)
    return script, seen


def run(coro):
    return asyncio.run(coro)


def new_call(lines=("hello",)):
    call = server.Call(sid="CA_TEST", caller=PAPA)
    call.segments = list(lines)
    server.CALLS[call.sid] = call
    return call


def test_escalation_heads_up_then_alert_once_each(family, llm, sent):
    script, _ = llm
    call = new_call()

    script.append(make_verdict("suspicious"))
    run(server.classify(call))
    assert [m.split("\n")[0] for m in messages(sent, 2)] == ["🟡 Fraud Shield heads-up"]
    assert messages(sent, 1)[0].startswith("🟡")

    call.segments.append("main CBI se hoon, paise bhejo")
    script.append(make_verdict("scam"))
    run(server.classify(call))
    child = messages(sent, 2)
    assert child[-1].startswith("🚨 FRAUD SHIELD ALERT") and "Roast:" in child[-1]
    assert "🔥" in messages(sent, 1)[-1]  # the victim sees the roast only at scam level

    # Same risk again: no repeat alerts
    before = len(sent)
    call.segments.append("aur kuch")
    script.append(make_verdict("scam"))
    run(server.classify(call))
    assert len(sent) == before


def test_verdict_never_downgrades(family, llm, sent):
    script, _ = llm
    call = new_call()
    script.append(make_verdict("scam"))
    run(server.classify(call))
    call.segments.append("theek hai, bye")
    script.append(make_verdict("safe"))
    run(server.classify(call))
    assert call.verdict.risk == "scam"


def test_safe_call_sends_nothing(family, llm, sent):
    script, _ = llm
    script.append(make_verdict("safe"))
    run(server.classify(new_call()))
    assert messages(sent) == []


def test_classify_skips_when_no_new_text_and_retries_after_llm_failure(family, llm, sent):
    script, seen = llm
    call = new_call()
    run(server.classify(call))  # LLM returns None (script empty)
    assert call.classified_upto == 0  # failure doesn't mark text as done
    script.append(make_verdict("safe"))
    run(server.classify(call))
    run(server.classify(call))  # nothing new: no LLM call
    assert len(seen) == 2


def test_classifier_sees_only_the_last_60_lines(llm):
    script, seen = llm
    script.append(make_verdict("safe"))
    run(server.classify(new_call([f"line {i}" for i in range(100)])))
    assert seen[0].splitlines()[0] == "line 40" and len(seen[0].splitlines()) == 60


def test_end_call_sends_summary_after_a_scam(family, llm, sent):
    script, _ = llm
    call = new_call()
    script.append(make_verdict("scam"))
    run(server.classify(call))
    run(server.end_call(call))
    assert call.status == "ended"
    assert "call ended" in messages(sent, 2)[-1] and "1930" in messages(sent, 2)[-1]
    before = len(sent)
    run(server.end_call(call))  # idempotent
    assert len(sent) == before


def test_safety_net_end_from_inside_classifier_loop_still_sends_summary(family, llm, sent, monkeypatch):
    """Regression: end_call() used to cancel the loop task it was running in, so the summary never went out."""
    script, _ = llm
    script.append(make_verdict("scam"))
    monkeypatch.setattr(server, "CLASSIFY_EVERY_SEC", 0)

    async def scenario():
        call = new_call()
        call.started = time.time() - 16 * 60  # past the 15-minute safety net
        call.loop_task = asyncio.create_task(server.classifier_loop(call))
        await asyncio.wait_for(call.loop_task, 2)
        return call

    call = run(scenario())
    assert call.status == "ended"
    assert "call ended" in messages(sent, 2)[-1]


def test_prune_calls_keeps_live_calls_and_caps_memory(monkeypatch):
    now = time.time()
    live = server.Call(sid="LIVE", caller=PAPA, started=now - 99999)
    old = server.Call(sid="OLD", caller=PAPA, started=now - 2 * 3600, status="ended")
    recent = server.Call(sid="RECENT", caller=PAPA, started=now - 60, status="ended")
    server.CALLS.update({c.sid: c for c in (live, old, recent)})
    server.prune_calls(now)
    assert set(server.CALLS) == {"LIVE", "RECENT"}

    monkeypatch.setattr(server, "MAX_CALLS", 5)
    for i in range(10):
        server.CALLS[f"E{i}"] = server.Call(sid=f"E{i}", caller=PAPA, started=now - 100 + i, status="ended")
    server.prune_calls(now)
    assert len(server.CALLS) == 5 and "LIVE" in server.CALLS and "E9" in server.CALLS


def test_verdict_schema_is_strict_for_structured_output():
    s = server.VERDICT_SCHEMA
    assert s["additionalProperties"] is False
    assert set(s["required"]) == set(server.Verdict.model_fields)
