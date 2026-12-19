"""Quiet hours, without a database: which scheduled things wait for the morning. A reminder the owner asked for keeps its time;
Smara's own follow-ups wait. (The database side is in test_quiet_reminders_db.py.)"""
import asyncio
from datetime import datetime
from types import SimpleNamespace

from src import clock, identity
from src.agent import extras
from src.agent.policy import SessionCtx
from src.config import Settings

NIGHT = Settings(quiet_start_hour=21, quiet_end_hour=8)


def ist(h, m=0, day=6):
    return datetime(2026, 12, day, h, m, tzinfo=clock.IST)


def test_an_owner_reminder_keeps_the_time_they_gave_at_night():
    assert clock.when_to_run(NIGHT, ist(21), asked_by_owner=True) == ist(21)
    assert clock.when_to_run(NIGHT, ist(23, 15), asked_by_owner=True) == ist(23, 15)
    assert clock.when_to_run(NIGHT, ist(3, 44), asked_by_owner=True) == ist(3, 44)


def test_a_follow_up_smara_plans_for_itself_waits_for_the_morning_at_night():
    assert clock.when_to_run(NIGHT, ist(21), asked_by_owner=False) == ist(8, 0, day=7)
    assert clock.when_to_run(NIGHT, ist(3, 44), asked_by_owner=False) == ist(8, 0)


def test_daytime_is_the_same_for_both():
    for asked in (True, False):
        assert clock.when_to_run(NIGHT, ist(15, 30), asked_by_owner=asked) == ist(15, 30)


def test_the_time_tool_says_owner_reminders_are_not_held(monkeypatch):
    monkeypatch.setattr(clock, "now", lambda: ist(21, 30))
    app = SimpleNamespace(state=SimpleNamespace(settings=NIGHT))
    r = asyncio.run(extras.get_current_time(app, SessionCtx("s", "t", "TRUSTED"), {}))
    assert r["business_hours_open"] is False
    assert "sent at the time they gave, day or night" in r["quiet_hours_apply_to"]


def test_the_self_knowledge_says_reminders_are_set_for_the_exact_time():
    text = identity.self_knowledge()
    assert "exact time they give, day or night" in text
    assert "messages to customers wait for the morning" in text
