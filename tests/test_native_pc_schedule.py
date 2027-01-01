"""The PC tells Hosted only routine names, next due times and trigger names, and only when the list changes (or every half hour)."""
from __future__ import annotations

import datetime as dt
import json

import pytest

from smara import native_pc_schedule as ps
from smara import native_triggers
from smara.native_routines import RoutineStore


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setenv("SMARA_ROUTINES_DB", str(tmp_path / "routines.sqlite"))
    monkeypatch.setenv("SMARA_TRIGGERS_DB", str(tmp_path / "triggers.sqlite"))
    monkeypatch.setenv("SMARA_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setattr("smara.native_background.schedules", lambda store: [
        {"id": "s1", "name": "Monday  sales report", "enabled": 1, "due": 1_800_000_000.0, "spec": {"objective": "secret steps"}},
        {"id": "s2", "name": "Paused one", "enabled": 0, "due": 1_800_000_000.0}])
    return tmp_path


def test_next_due_for_each_kind_of_clock():
    now = dt.datetime(2027, 1, 6, 12, 0).timestamp()                 # a Wednesday
    assert dt.datetime.fromtimestamp(ps._next_due({"every": "day", "at": "09:00"}, now)) == dt.datetime(2027, 1, 7, 9, 0)
    assert dt.datetime.fromtimestamp(ps._next_due({"every": "week", "weekday": "Monday", "at": "10:30"}, now)) == dt.datetime(2027, 1, 11, 10, 30)
    assert dt.datetime.fromtimestamp(ps._next_due({"every": "month", "day": 5, "at": "09:00"}, now)) == dt.datetime(2027, 2, 5, 9, 0)
    assert ps._next_due({"every": "sweep"}, now) is None


def test_only_names_times_and_trigger_names_are_sent(env, tmp_path_factory):
    routines = RoutineStore()
    draft = routines.draft(name="Dues reminders", employee="kiran", employee_name="Kiran", kind="replay",
                           trigger={"every": "day", "at": "09:00"}, steps=[{"tool": "crm_find", "segment": {"gst": "monthly"}}],
                           scope={"tools": ["crm_find"], "segment": {"gst": "monthly"}, "limits": {"per_run": 5, "per_day": 5}})
    routines.approve(draft["id"], draft["card_hash"])
    watched = tmp_path_factory.mktemp("Bills")
    native_triggers.create({"kind": "folder", "folder": str(watched), "task": "Enter each bill", "file_types": ["pdf"]},
                           employee={"id": "isha", "name": "Isha"}, workspace=str(env))
    listed = ps.items(store=None)
    assert {i["kind"] for i in listed} == {"routine", "trigger"}
    names = [i["name"] for i in listed]
    assert "Monday sales report" in names and "Paused one" not in names and "Dues reminders" in names
    assert any("new PDF file lands in" in n for n in names)
    assert "secret steps" not in json.dumps(listed) and "Enter each bill" not in json.dumps(listed)


class Reply:
    def __init__(self, status):
        self.status_code = status


class Connector:
    server, headers = "https://hosted.test", {"Authorization": "Bearer x"}

    def __init__(self, status=200):
        self.sent, self.status = [], status
        self.http = self

    def put(self, url, headers, json, timeout):
        self.sent.append((url, json))
        return Reply(self.status)


def test_sent_on_change_or_every_half_hour_never_more_often():
    now = [1000.0]
    sender, conn = ps.Sender(clock=lambda: now[0]), Connector()
    assert sender.maybe_send(conn, None) and conn.sent[0][0].endswith("/bridge/schedule")
    now[0] += ps.CHECK_S + 1
    assert not sender.maybe_send(conn, None)                          # same list: not sent again
    now[0] += 5
    assert not sender.maybe_send(conn, None)                          # looked less than a minute ago
    now[0] += ps.RESEND_S
    assert sender.maybe_send(conn, None) and len(conn.sent) == 2


def test_a_failed_send_is_tried_again_at_the_next_look():
    now = [1000.0]
    sender, conn = ps.Sender(clock=lambda: now[0]), Connector(status=503)
    assert not sender.maybe_send(conn, None)
    conn.status = 200
    now[0] += ps.CHECK_S + 1
    assert sender.maybe_send(conn, None) and len(conn.sent) == 2
