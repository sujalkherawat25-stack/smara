"""When the owner's PC is off at a routine's time, Hosted tells the owner once what did not run; nothing is run in its place."""
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI
from test_agent_db import OWNER, env, one  # noqa: F401
from test_pc_tasks_db import pc, tap, texts

from src.bridge import pc_schedule
from src.ingest.dispatch import dispatch


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(pc_schedule.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


def notes(env):
    return [t for t in texts(env) if t and t.startswith("Smara wasn't running on your PC")]


async def last_seen(env, when: datetime):
    async with env.pool.connection() as c:
        await c.execute("UPDATE bridge_devices SET last_seen_at = %s WHERE tenant_id = %s", (when, env.t.id))


async def test_a_routine_the_pc_missed_is_reported_once_with_what_it_was_watching(env):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))
    now = datetime.now(timezone.utc)
    async with api(env) as http:
        put = await http.put("/bridge/schedule", headers=headers, json={"items": [
            {"key": "bg:1", "name": "Monday sales report", "kind": "routine", "due_at": (now - timedelta(hours=1)).timestamp()},
            {"key": "rt:2", "name": "Dues reminders", "kind": "routine", "due_at": (now + timedelta(hours=5)).timestamp()},
            {"key": "tr:3", "name": "a new PDF file lands in Bills", "kind": "trigger"}]})
        assert put.json() == {"ok": True, "items": 3}
    await last_seen(env, now - timedelta(hours=3))
    assert await pc_schedule.alert_missed(env.app, now) == 1
    [text] = notes(env)
    assert "Monday sales report" in text and "Dues reminders" not in text
    assert "not watching for: a new PDF file lands in Bills" in text and "runs once as soon as Smara is open" in text
    assert all(m["to"] == OWNER for m in env.app.state.wa.sent)
    assert await pc_schedule.alert_missed(env.app, now + timedelta(minutes=5)) == 0       # once per due time


async def test_no_note_when_the_pc_was_on_or_the_time_just_passed(env):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))
    now = datetime.now(timezone.utc)
    async with api(env) as http:
        await http.put("/bridge/schedule", headers=headers, json={"items": [
            {"key": "a", "name": "Ran fine", "kind": "routine", "due_at": (now - timedelta(hours=1)).timestamp()},
            {"key": "b", "name": "Just now", "kind": "routine", "due_at": (now - timedelta(minutes=5)).timestamp()},
            {"key": "c", "name": "Long ago", "kind": "routine", "due_at": (now - timedelta(days=3)).timestamp()}]})
    await last_seen(env, now - timedelta(minutes=30))             # seen after "Ran fine" was due: the PC ran it
    assert await pc_schedule.alert_missed(env.app, now) == 0
    assert not notes(env)


async def test_a_new_list_replaces_the_old_and_only_a_signed_in_pc_can_send_one(env):
    async with api(env) as http:
        assert (await http.put("/bridge/schedule", json={"items": []})).status_code == 401
        headers = await pc(env)
        await http.put("/bridge/schedule", headers=headers, json={"items": [{"key": "old", "name": "Old", "kind": "routine", "due_at": 1.0}]})
        await http.put("/bridge/schedule", headers=headers, json={"items": [{"key": "new", "name": "New", "kind": "trigger"}]})
        for bad in ({"items": [{"key": "a b", "name": "x", "kind": "routine"}]}, {"items": [{"key": "a", "name": " ", "kind": "routine"}]},
                    {"items": [{"key": "a", "name": "x", "kind": "send"}]},
                    {"items": [{"key": f"k{n}", "name": "x", "kind": "trigger"} for n in range(pc_schedule.MAX_ITEMS + 1)]}):
            assert (await http.put("/bridge/schedule", headers=headers, json=bad)).status_code == 422, bad
    row = await one(env.pool, "SELECT count(*) AS n, max(key) AS k FROM pc_schedule WHERE tenant_id = %s", env.t.id)
    assert row["n"] == 1 and row["k"] == "new"


async def test_at_most_one_note_in_six_hours(env):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))
    now = datetime.now(timezone.utc)
    async with api(env) as http:
        await http.put("/bridge/schedule", headers=headers, json={"items": [
            {"key": "a", "name": "Morning check", "kind": "routine", "due_at": (now - timedelta(hours=1)).timestamp()},
            {"key": "b", "name": "Noon check", "kind": "routine", "due_at": (now + timedelta(hours=2)).timestamp()}]})
    await last_seen(env, now - timedelta(hours=3))
    assert await pc_schedule.alert_missed(env.app, now) == 1
    assert await pc_schedule.alert_missed(env.app, now + timedelta(hours=3)) == 0          # Noon missed too, but too soon
    assert await pc_schedule.alert_missed(env.app, now + timedelta(hours=7)) == 1
    assert "Noon check" in notes(env)[-1] and "Morning check" not in notes(env)[-1]
