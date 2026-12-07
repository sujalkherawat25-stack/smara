"""Guards found in the 5 Dec 2026 audit. One turn has a hard token and time limit and checks the day's allowance while it runs;
every model call is counted (the JSON checks too) with its cached tokens, stop reason and effort; an approved customer message
deferred out of quiet hours is never sent twice; a closed cloud browser leaves nothing running. Offline: no database, no provider."""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time

import httpx
import pytest

from src import agent_loop as al
from src.loop import tasks
from src.loop.llm import LLM, METER_FOR, usage_of

BASE = "http://llm.test/v1"


def provider(body):
    async def make():
        llm = LLM(BASE, "k", "glm5.3-flash", agent_model="glm5.3", max_backoff_s=0.01)
        for k in llm._keys:
            await k.http.aclose()
            k.http = httpx.AsyncClient(base_url=BASE, transport=httpx.MockTransport(lambda req: httpx.Response(200, json=body)))
        return llm
    return make()


ANSWER = {"choices": [{"message": {"role": "assistant", "content": '{"law": false}'}, "finish_reason": "length"}],
          "usage": {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940, "prompt_tokens_details": {"cached_tokens": 600}}}


def test_a_call_says_what_it_used_cached_tokens_stop_reason_and_effort():
    u = usage_of(ANSWER, "glm5.3", "max")
    assert (u["prompt"], u["completion"], u["total"], u["cached"], u["finish"], u["effort"]) == (900, 40, 940, 600, "length", "max")
    assert usage_of({"choices": [{}], "usage": {"prompt_cache_hit_tokens": 7, "total_tokens": 9}}, "deepseek")["cached"] == 7
    assert usage_of({}, "m") == {"model": "m", "prompt": 0, "completion": 0, "total": 0, "cached": 0, "finish": "", "effort": ""}


async def test_the_json_calls_are_counted_against_the_account_that_asked():
    llm = await provider(ANSWER)
    counted = []

    async def meter(tenant, sid, usage):
        counted.append((tenant, sid, usage))
    llm.meter = meter
    await llm.json("sys", "hi", purpose="triage")                    # nothing set: logged, not counted
    assert counted == []
    METER_FOR.set(("t1", "s1"))
    await llm.json("sys", "hi", purpose="triage")
    assert counted[0][:2] == ("t1", "s1") and counted[0][2]["total"] == 940 and counted[0][2]["caller"] == "triage"
    assert counted[0][2]["cached"] == 600 and counted[0][2]["effort"] == "low"


async def test_an_agent_step_carries_cached_tokens_stop_reason_and_effort():
    llm = await provider(ANSWER)
    msg = await llm.chat([{"role": "user", "content": "x"}], [], effort="max")
    assert msg["_usage"]["cached"] == 600 and msg["_usage"]["finish"] == "length" and msg["_usage"]["effort"] == "max"


class Pool:
    """Enough of a pool for _record_usage: it fails, as a database might, and the turn still counts the tokens."""
    def connection(self):
        raise RuntimeError("no database here")


async def test_every_recorded_call_counts_toward_the_running_turn():
    turn = {"tokens": 0}
    al.TURN_USED.set(turn)
    await al._record_usage(Pool(), {"tenant_id": "t", "id": "s"}, {"model": "m", "prompt": 1, "completion": 1, "total": 5000})
    await al._record_usage(Pool(), {"tenant_id": "t", "id": "s"}, {"model": "m", "prompt": 1, "completion": 1, "total": 0})
    assert turn["tokens"] == 5000


class Tenant:
    id, limits_exempt, limit_until, limit_times = "t", False, None, 1


class Settings:
    owner_daily_tokens = 4_000_000


async def test_a_turn_stops_at_its_token_or_time_limit_or_when_the_day_is_used_up(monkeypatch):
    now = time.monotonic()
    used = {"tokens": 1_000_000}

    async def usage(pool, tenant_id):
        return {"msgs": 0, "files": 0, **used}
    monkeypatch.setattr(al.limits, "usage", usage)
    assert await al.turn_limit(None, Settings(), Tenant(), {"tokens": 10_000}, now) == ""
    assert await al.turn_limit(None, Settings(), Tenant(), {"tokens": al.TURN_MAX_TOKENS}, now) == "tokens"
    assert await al.turn_limit(None, Settings(), Tenant(), {"tokens": 0}, now - al.TURN_MAX_S) == "time"
    turn = {"tokens": al.ALLOWANCE_EVERY}
    assert await al.turn_limit(None, Settings(), Tenant(), turn, now) == ""             # checked, still room
    assert turn["next_check"] == 2 * al.ALLOWANCE_EVERY
    used["tokens"] = 4_000_000                                                           # Desktop or another chat used the rest
    assert await al.turn_limit(None, Settings(), Tenant(), turn, now) == ""             # not checked again before the next step
    turn["tokens"] = turn["next_check"]
    assert await al.turn_limit(None, Settings(), Tenant(), turn, now) == "allowance"
    exempt = Tenant()
    exempt.limits_exempt = True
    assert await al.turn_limit(None, Settings(), exempt, {"tokens": al.ALLOWANCE_EVERY}, now) == ""


def test_every_stop_reason_has_a_note_for_the_owner():
    assert set(al.STOP_NOTES) == {"steps", "tokens", "time", "allowance"}


async def test_a_deferred_customer_message_is_never_sent_twice(monkeypatch):
    """The first try sent it and then failed (the note to the owner did not go): the retry must not send it again."""
    sent, told = [], []
    claimed = set()

    async def by_id(pool, tid):
        return type("T", (), {"id": tid, "owner_phone": "910000000000"})()

    async def claim(pool, task_id):
        if task_id in claimed:
            return False
        claimed.add(task_id)
        return True

    async def deliver(app, ctx, tenant, payload):
        sent.append(payload["text"])
        return {"sent": True}

    async def to_owner(app, tenant, payload, **kw):
        raise RuntimeError("owner note failed")

    async def tell(app, tenant, text):
        told.append(text)

    async def sent_since(pool, t):
        return True
    from src.agent import actions
    monkeypatch.setattr(tasks.tenants, "by_id", by_id)
    monkeypatch.setattr(tasks, "claim_send", claim)
    monkeypatch.setattr(tasks, "sent_since", sent_since)
    monkeypatch.setattr(actions, "deliver_message", deliver)
    monkeypatch.setattr(tasks, "send_to_owner", to_owner)
    monkeypatch.setattr(tasks, "_tell", tell)
    app = type("A", (), {"state": type("S", (), {"pool": None})()})()
    t = {"id": "task-1", "tenant_id": "t", "kind": "send_message", "created_by_session": None,
         "payload": {"to": "p", "text": "Payment reminder", "label": "Ravi"}}
    await tasks._run_one(app, t)          # sends; the failed owner note no longer fails the task
    await tasks._run_one(app, t)          # a retry (or a reclaim after a crash) finds it already started
    assert sent == ["Payment reminder"] and told == ["The approved message to Ravi was already sent."]


async def test_when_it_is_unknown_whether_it_went_the_owner_gets_the_text_to_send_themself(monkeypatch):
    told = []

    async def by_id(pool, tid):
        return type("T", (), {"id": tid, "owner_phone": "910000000000"})()

    async def no(*a):
        return False

    async def tell(app, tenant, text):
        told.append(text)
    monkeypatch.setattr(tasks.tenants, "by_id", by_id)
    monkeypatch.setattr(tasks, "claim_send", no)
    monkeypatch.setattr(tasks, "sent_since", no)
    monkeypatch.setattr(tasks, "_tell", tell)
    app = type("A", (), {"state": type("S", (), {"pool": None})()})()
    await tasks._run_one(app, {"id": "x", "tenant_id": "t", "kind": "send_message", "created_by_session": None,
                               "payload": {"to": "p", "text": "Payment reminder", "label": "Ravi"}})
    assert "may not have gone out" in told[0] and "Payment reminder" in told[0]


@pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX; the cloud browser runs on Linux")
def test_closing_a_worker_also_ends_what_it_started():
    from src.box.browser_session import stop_worker
    proc = subprocess.Popen(["sh", "-c", "sleep 300 & echo $!; wait"], stdout=subprocess.PIPE, text=True, start_new_session=True)
    child = int(proc.stdout.readline())
    stop_worker(proc, grace_s=1)
    assert proc.poll() is not None
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        with open(f"/proc/{child}/stat") as f:
            if f.read().split()[2] == "Z":          # dead, waiting only for its new parent to collect it
                break
        time.sleep(0.1)
    else:
        pytest.fail("the worker's child was left running")


@pytest.mark.skipif(os.name != "posix" or not shutil.which("Xvfb"), reason="needs Xvfb (the server image has it)")
def test_each_virtual_screen_gets_a_free_number_and_two_never_collide(monkeypatch):
    from src.box.tools import start_virtual_display
    monkeypatch.delenv("DISPLAY", raising=False)
    first = start_virtual_display()
    one = os.environ.pop("DISPLAY")
    second = start_virtual_display()
    two = os.environ.pop("DISPLAY")
    try:
        assert first and second and one != two
    finally:
        for p in (first, second):
            if p:
                p.kill()
                p.wait()


def test_the_worker_start_does_not_wait_forever_for_a_worker_that_never_answers(monkeypatch):
    from src.box import browser_session as bs
    script = "import time; time.sleep(30)"
    real = subprocess.Popen
    monkeypatch.setattr(bs.subprocess, "Popen", lambda args, **kw: real([sys.executable, "-c", script], **kw))
    sessions = bs.BrowserSessions(start_timeout_s=1)
    started = time.monotonic()
    with pytest.raises(RuntimeError, match="failed to start"):
        sessions._start()
    assert time.monotonic() - started < 10
