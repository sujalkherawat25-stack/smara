"""The memory lookup on each owner message waits as long as Continuum's own limit, and a slow lookup is not asked twice.

Dec 2026: the account with the most notes took 3.1-4.0 s per lookup (Continuum ranks up to 64 notes, 2.7 s); Smara gave up
at 3 s, asked again, gave up again, and every message from that person went without its memory after 6 s of waiting."""
import asyncio
import time
from types import SimpleNamespace

from src.agent import prompt


def _app(resolve):
    return SimpleNamespace(state=SimpleNamespace(continuum=SimpleNamespace(resolve=resolve)))


def _run(coro):
    return asyncio.run(coro)


def test_the_wait_covers_continuums_own_limit():
    # Continuum waits up to 1.5 s for its ranker and ranks for up to 3 s before it answers unranked (its config:
    # retrieval_rerank_queue_timeout_seconds, retrieval_rerank_inference_timeout_seconds), plus the search itself.
    assert prompt.MEMORY_TIMEOUT_S >= 1.5 + 3.0 + 0.5


def test_a_slow_answer_inside_the_wait_is_used(monkeypatch):
    monkeypatch.setattr(prompt, "MEMORY_TIMEOUT_S", 0.6)
    calls = []

    async def resolve(**kw):
        calls.append(kw)
        await asyncio.sleep(0.35)            # slower than half the wait, as the 3.3 s lookups were against the old 3 s
        return {"resolution": {"state_card": "Owner sends GST files on the 10th."}}
    card, ok = _run(prompt._resolve_once(_app(resolve), "scope", "gst kab"))
    assert ok and card == "Owner sends GST files on the 10th." and len(calls) == 1


def test_a_timeout_is_not_asked_again_and_never_waits_past_the_limit(monkeypatch):
    monkeypatch.setattr(prompt, "MEMORY_TIMEOUT_S", 0.3)
    calls = []

    async def resolve(**kw):
        calls.append(kw)
        await asyncio.sleep(5)
    started = time.monotonic()
    card, ok = _run(prompt._resolve_once(_app(resolve), "scope", "gst kab"))
    assert (card, ok) == ("", False)
    assert len(calls) == 1, "a slow service is not asked a second time"
    assert time.monotonic() - started < 0.6


def test_a_quick_failure_is_asked_again_within_the_same_wait(monkeypatch):
    monkeypatch.setattr(prompt, "MEMORY_TIMEOUT_S", 1.0)
    calls = []

    async def resolve(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise ConnectionError("dropped")
        return {"resolution": {"state_card": "Owner prefers Hindi."}}
    assert _run(prompt._resolve_once(_app(resolve), "scope", "q")) == ("Owner prefers Hindi.", True)
    assert len(calls) == 2


def test_an_outage_gives_up_after_the_tries(monkeypatch):
    monkeypatch.setattr(prompt, "MEMORY_TIMEOUT_S", 1.0)
    calls = []

    async def resolve(**kw):
        calls.append(kw)
        raise ConnectionError("down")
    assert _run(prompt._resolve_once(_app(resolve), "scope", "q")) == ("", False)
    assert len(calls) == prompt.MEMORY_TRIES
