"""A restart in the middle of something: the person still gets an answer, and nothing they approved is done twice."""
import asyncio
import json
from types import SimpleNamespace

from test_phase_b_db import make_app, one, pool, seed  # noqa: F401

from src import agent_loop, tenants
from src.ingest import dispatch as d
from src.ingest.payload import InboundMessage
from src.loop import restart


async def owner_of(pool):
    return (await seed(pool))[0]


def note(sender, wamid="wamid.R1", **more):
    return InboundMessage(wamid=wamid, sender=sender, kind="text", text="kal 9 baje yaad dilana", **more)


async def session(pool, tenant, messages, *, pending=None, age="1 minute"):
    row = await one(pool, "INSERT INTO agent_sessions (tenant_id, trust, trigger, status, messages, pending, channel, updated_at) VALUES "
                    "(%s, 'TRUSTED', 'owner_message', 'RUNNING', %s, %s, 'whatsapp', now() - %s::interval) RETURNING id",
                    tenant.id, json.dumps(messages), json.dumps(pending) if pending else None, age)
    return str(row["id"])


ASKED = [{"role": "system", "content": "s"}, {"role": "user", "content": "gst rate?"}]


def quiet(monkeypatch):
    runs, said = [], []

    async def run(app, sid, fallback=None):
        runs.append(sid)

    async def finish(app, row, text):
        said.append(text)
    monkeypatch.setattr(agent_loop, "_run", run)
    monkeypatch.setattr(agent_loop, "_finish", finish)
    return runs, said


def test_a_message_survives_being_kept():
    msg = InboundMessage(wamid="app:1:2", sender="9198", kind="document", channel="app", uploads=({"id": "a", "name": "b.pdf", "mime": "x"},), file_refs=("local:1:b",))
    assert restart.unpack(json.loads(restart.pack(msg))) == msg


async def test_a_message_taken_in_and_cut_off_is_handled_once_after_the_restart(pool, monkeypatch):
    app, tenant, got = make_app(pool), await owner_of(pool), []
    quiet(monkeypatch)
    msg = note(tenant.owner_phone)

    async with pool.connection() as c:                      # what a killed server leaves: taken in, never finished
        await c.execute("INSERT INTO processed_messages (wamid, payload) VALUES (%s, %s)", (msg.wamid, restart.pack(msg)))

    async def handle(app, owner, m):
        got.append((str(owner.id), m))
    monkeypatch.setattr(d, "handle_owner", handle)
    assert (await restart.recover(app))["messages"] == 1
    await asyncio.gather(*app.state.bg)
    assert got == [(str(tenant.id), msg)]
    assert (await one(pool, "SELECT payload FROM processed_messages WHERE wamid = %s", msg.wamid))["payload"] is None
    assert (await restart.recover(app))["messages"] == 0
    await d.dispatch(app, msg)                              # Meta sending it again changes nothing
    assert len(got) == 1


async def test_a_server_being_stopped_keeps_the_message_it_was_on(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    begun = asyncio.Event()

    async def slow(*a):
        begun.set()
        await asyncio.sleep(60)
    monkeypatch.setattr(d, "handle_owner", slow)
    task = asyncio.create_task(d.dispatch(app, note(tenant.owner_phone, "wamid.S1")))
    await begun.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert (await one(pool, "SELECT payload FROM processed_messages WHERE wamid = 'wamid.S1'"))["payload"]


async def test_half_an_emoji_does_not_lose_the_message(pool, monkeypatch):
    app, tenant, got = make_app(pool), await owner_of(pool), []

    async def handle(app, owner, m):
        got.append(m)
    monkeypatch.setattr(d, "handle_owner", handle)
    await d.dispatch(app, InboundMessage(wamid="wamid.E1", sender=tenant.owner_phone, kind="text", text="ok \ud83d\x00 done"))
    assert len(got) == 1


async def test_deleting_the_account_removes_a_message_kept_for_a_restart(pool):
    from src.erasure import _erase_rows
    tenant = await owner_of(pool)
    async with pool.connection() as c:
        for wamid, sender in (("wamid.D1", tenant.owner_phone), ("wamid.D2", "919800000099")):
            await c.execute("INSERT INTO processed_messages (wamid, payload) VALUES (%s, %s)", (wamid, restart.pack(note(sender, wamid))))
    await _erase_rows(pool, tenant)
    async with pool.connection() as c:
        left = await (await c.execute("SELECT wamid FROM processed_messages WHERE payload IS NOT NULL")).fetchall()
    assert [r["wamid"] for r in left] == ["wamid.D2"]


async def test_a_handled_or_admin_message_leaves_nothing_behind(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)

    async def handle(*a):
        return None

    async def yes(*a):
        return True
    monkeypatch.setattr(d, "handle_owner", handle)
    await d.dispatch(app, note(tenant.owner_phone, "wamid.H1"))
    monkeypatch.setattr(d.admin_wa, "handle", yes)
    await d.dispatch(app, note(tenant.owner_phone, "wamid.H2"))
    assert (await one(pool, "SELECT count(*) n FROM processed_messages WHERE wamid LIKE 'wamid.H%%' AND payload IS NOT NULL"))["n"] == 0


async def test_an_old_message_is_dropped_not_answered_late(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    msg = note(tenant.owner_phone, "wamid.O1")
    async with pool.connection() as c:
        await c.execute("INSERT INTO processed_messages (wamid, payload, received_at) VALUES (%s, %s, now() - interval '7 hours')", (msg.wamid, restart.pack(msg)))
    assert (await restart.recover(app))["messages"] == 0
    assert (await one(pool, "SELECT payload FROM processed_messages WHERE wamid = %s", msg.wamid))["payload"] is None


async def test_a_run_cut_off_goes_on_once_then_says_so(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    runs, said = quiet(monkeypatch)
    sid = await session(pool, tenant, ASKED)
    await restart.recover(app)
    await asyncio.gather(*app.state.bg)
    assert sid in runs and said == []
    assert (await one(pool, "SELECT messages FROM agent_sessions WHERE id = %s", sid))["messages"][-1]["content"] == restart.NOTE
    runs.clear()
    await restart.recover(app)                              # it brought the server down again
    await asyncio.gather(*app.state.bg)
    assert sid not in runs and said == [restart.SORRY]
    assert (await one(pool, "SELECT status FROM agent_sessions WHERE id = %s", sid))["status"] == "FAILED"


async def test_a_run_under_way_when_the_server_is_stopped_is_taken_up_at_the_next_start(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    begun = asyncio.Event()

    async def thinking(*a, **k):
        begun.set()
        await asyncio.sleep(60)
    app.state.llm = SimpleNamespace(enabled=True, chat=thinking)
    monkeypatch.setattr(agent_loop.triage, "look", nothing)
    monkeypatch.setattr(agent_loop, "build_system", nothing)
    sid = await session(pool, tenant, ASKED)
    agent_loop._spawn(app, agent_loop._run(app, sid))
    await asyncio.wait_for(begun.wait(), 20)
    await restart.stop_work(app)
    assert (await one(pool, "SELECT status FROM agent_sessions WHERE id = %s", sid))["status"] == "RUNNING"
    runs, _ = quiet(monkeypatch)
    await restart.recover(app)
    await asyncio.gather(*app.state.bg, return_exceptions=True)
    assert sid in runs


async def nothing(*a, **k):
    return None


async def test_an_approved_step_that_was_under_way_is_never_repeated(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    runs, said = quiet(monkeypatch)
    sid = await session(pool, tenant, ASKED, pending={"call_id": "c", "name": "send_whatsapp_message", "args": {}})
    await restart.recover(app)
    assert sid not in runs and said == [restart.SORRY_APPROVED]


async def test_an_old_cut_off_run_is_closed_quietly(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    runs, said = quiet(monkeypatch)
    sid = await session(pool, tenant, ASKED, age="1 day")
    await restart.recover(app)
    assert sid not in runs and said == [] and (await one(pool, "SELECT status FROM agent_sessions WHERE id = %s", sid))["status"] == "FAILED"


async def test_a_message_whose_run_had_started_is_not_answered_twice(pool, monkeypatch):
    app, tenant = make_app(pool), await owner_of(pool)
    runs, _ = quiet(monkeypatch)
    msg = note(tenant.owner_phone, "wamid.T1")
    async with pool.connection() as c:
        await c.execute("INSERT INTO processed_messages (wamid, payload, received_at) VALUES (%s, %s, now() - interval '5 minutes')", (msg.wamid, restart.pack(msg)))
    sid = await session(pool, tenant, ASKED)
    assert (await restart.recover(app))["messages"] == 0
    await asyncio.gather(*app.state.bg)
    assert sid in runs


def test_a_restart_earlier_in_the_same_chat_does_not_count_against_a_new_message():
    said = lambda text: {"role": "user", "content": text}
    before = [said("first"), said(restart.NOTE), {"role": "assistant", "content": "answered"}, said("second")]
    assert not restart._already_taken_up(before)
    assert restart._already_taken_up([*before, said(restart.NOTE), {"role": "assistant", "content": ""}, said("[system note] go on")])
