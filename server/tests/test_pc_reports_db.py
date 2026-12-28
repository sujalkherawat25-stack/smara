"""A report from the owner's PC reaches only the owner, once per key, held at night, and a PC cannot flood the owner."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
from fastapi import FastAPI
from test_agent_db import OWNER, env, one  # noqa: F401
from test_pc_tasks_db import pc, tap, texts

from src import clock
from src.bridge import pc_reports
from src.ingest.dispatch import dispatch

IST = timezone(timedelta(hours=5, minutes=30))


def api(env):
    app = FastAPI()
    app.state = env.app.state
    app.include_router(pc_reports.router)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bridge.test")


def reports(env):
    return [t for t in texts(env) if t and t.startswith(pc_reports.HEAD)]


async def test_a_report_reaches_the_owner_once_by_its_key(env):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))                                 # the owner has written: WhatsApp's window is open
    async with api(env) as http:
        text = "Daily client check, 28 Dec: 3 reminders sent by your routines; 2 messages wait for you in Smara."
        first = await http.post("/bridge/reports", headers=headers, json={"key": "desk:dev:2026-12-28", "text": text})
        assert first.status_code == 200 and first.json()["ok"] and first.json()["channel"] == "whatsapp"
        again = await http.post("/bridge/reports", headers=headers, json={"key": "desk:dev:2026-12-28", "text": text})
        assert again.json() == {"ok": True, "repeat": True}
        assert reports(env) == [f"{pc_reports.HEAD}\n\n{text}"]
        assert all(m["to"] == OWNER for m in env.app.state.wa.sent)


async def test_only_a_signed_in_pc_can_report_and_only_plain_keys(env):
    async with api(env) as http:
        assert (await http.post("/bridge/reports", json={"key": "a", "text": "x"})).status_code == 401
        assert (await http.post("/bridge/reports", headers={"Authorization": "Bearer made-up"}, json={"key": "a", "text": "x"})).status_code == 401
        headers = await pc(env)
        for bad in ({"key": "a b", "text": "x"}, {"key": "", "text": "x"}, {"key": "k" * 121, "text": "x"}, {"key": "a", "text": "   "},
                    {"key": "a", "text": "x" * 3501}, {"key": "a", "text": "x", "to": "+910000000000"}):
            status = (await http.post("/bridge/reports", headers=headers, json=bad)).status_code
            assert status == 422 or (status == 200 and "to" in bad), bad
    assert all(m["to"] == OWNER for m in env.app.state.wa.sent)              # a "to" field is ignored: only the owner


async def test_a_pc_cannot_flood_the_owner(env):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))
    async with api(env) as http:
        for n in range(pc_reports.REPORTS_PER_DAY):
            assert (await http.post("/bridge/reports", headers=headers, json={"key": f"r{n}", "text": f"report {n}"})).status_code == 200
        over = await http.post("/bridge/reports", headers=headers, json={"key": "one-more", "text": "report"})
        assert over.status_code == 429
        assert (await http.post("/bridge/reports", headers=headers, json={"key": "r0", "text": "report 0"})).json()["repeat"]
    assert len(reports(env)) == pc_reports.REPORTS_PER_DAY


async def test_at_night_a_report_waits_for_the_morning(env, monkeypatch):
    headers = await pc(env)
    await dispatch(env.app, tap("nothing:0"))
    monkeypatch.setattr(env.app.state, "settings", replace(env.app.state.settings, quiet_start_hour=21, quiet_end_hour=8))
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 28, 23, 30, tzinfo=IST))
    async with api(env) as http:
        night = await http.post("/bridge/reports", headers=headers, json={"key": "desk:night", "text": "Nothing urgent."})
    assert night.json()["channel"] == "held" and not reports(env)
    held = await one(env.pool, "SELECT kind, status FROM outbound_messages WHERE tenant_id = %s AND status = 'held'", env.t.id)
    assert held["kind"] == "owner_note"


async def test_a_shop_without_an_owner_yet_does_not_use_up_the_key(env, monkeypatch):
    headers = await pc(env)
    owner = pc_reports._owner

    async def nobody(app, tid):
        return None
    monkeypatch.setattr(pc_reports, "_owner", nobody)
    async with api(env) as http:
        assert (await http.post("/bridge/reports", headers=headers, json={"key": "desk:later", "text": "x"})).status_code == 404
        monkeypatch.setattr(pc_reports, "_owner", owner)
        await dispatch(env.app, tap("nothing:0"))
        later = await http.post("/bridge/reports", headers=headers, json={"key": "desk:later", "text": "x"})
    assert later.status_code == 200 and "repeat" not in later.json() and len(reports(env)) == 1
