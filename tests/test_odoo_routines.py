"""Odoo routines: learned from what really ran in a chat, approved once on a card, then run in code on a schedule, drafts only."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import odoo_sample_data as data  # noqa: E402
from fake_odoo import KEY, FakeOdoo  # noqa: E402
from test_native_odoo import lab  # noqa: E402,F401  (the fixture)

from smara import native_odoo, odoo_routines  # noqa: E402
from smara.business import odoo  # noqa: E402
from smara.business.core import BizError  # noqa: E402
from smara.native_routines import RoutineStore, clean_steps  # noqa: E402


def learn_and_approve(lab, **learn) -> dict:
    lab.desk.call("odoo_draft_purchase", {"reorder": True, "source_ref": "reorder in chat"})
    lab.desk.call("odoo_dues_drafts", {})
    made = lab.desk.call("odoo_routine_learn", {"name": "Morning back office", "every": "day", "at": "08:30", **learn})
    done = lab.desk.call("odoo_routine_approve", {"routine_id": made["routine_id"], "card_hash": made["card_hash"], "card": made["card"]})
    assert done["state"] == "active"
    return {**made, **done}


def fresh_odoo(lab):
    """The next morning's Odoo: the same made-up books, as if the chat's drafts had been dealt with."""
    fake = FakeOdoo()
    app = odoo.Odoo("http://odoo.test", "fake_lab", lambda: KEY, pause=lambda _s: None, client=httpx.Client(transport=fake.transport()),
                    today=lambda: data.TODAY)

    def make(workspace, session=""):
        return native_odoo.OdooDesk(workspace, app=app, pause=lambda _s: None, today=lambda: data.TODAY, session=session)
    return fake, make


def phone(lab) -> list[dict]:
    path = lab.tmp / "phone.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def test_the_card_says_drafts_only_and_what_is_never_covered(lab):
    made = learn_and_approve(lab)
    card = made["card"]
    assert "every day at 08:30" in card and "DRAFT purchase order per vendor" in card and "nothing is sent" in card
    assert "Confirming an order, posting an invoice or bill, recording a payment, cancelling" in card and "never covered" in card
    assert str(lab.work) in card                      # where its files go
    routine = RoutineStore().get(made["routine_id"])
    assert routine["kind"] == "odoo" and [s["tool"] for s in routine["steps"]] == ["odoo_reorder", "odoo_dues", "odoo_routine_report"]


def test_only_what_really_ran_can_be_learned(lab):
    with pytest.raises(BizError) as caught:
        lab.desk.call("odoo_routine_learn", {"name": "Nothing yet", "every": "week"})
    assert "Nothing to repeat ran today" in caught.value.message
    lab.desk.call("odoo_report", {"report": "gst_summary"})
    made = lab.desk.call("odoo_routine_learn", {"name": "Monthly GST", "every": "month", "day": 2, "only": ["gst"]})
    assert "GST summary" in made["card"] and "reorder" not in made["card"] and "on day 2 of every month" in made["card"]


def hand_order(lab, vendor: dict, ref: str, qty=None):
    lab.desk.call("odoo_draft_purchase", {"vendor_id": vendor["vendor_id"], "source_ref": ref,
                                          "lines": [{"product_id": line["product_id"], "qty": qty or line["order_qty"]} for line in vendor["lines"]]})


def test_reorder_done_by_hand_from_the_list_is_the_same_job(lab):
    plan = lab.desk.call("odoo_report", {"report": "reorder"})
    hand_order(lab, plan["by_vendor"][0], "reorder by hand")
    made = lab.desk.call("odoo_routine_learn", {"name": "Monday reorder", "every": "week", "weekday": "Monday", "at": "09:00"})
    assert "DRAFT purchase order per vendor" in made["card"] and "every Monday at 09:00" in made["card"]


def test_a_purchase_order_without_the_reorder_list_is_not_the_reorder_job(lab):
    plan = lab.app.reorder()                               # read straight from Odoo here: the chat never looked at the list
    hand_order(lab, plan["by_vendor"][0], "one-off order", qty=5)
    with pytest.raises(BizError) as caught:
        lab.desk.call("odoo_routine_learn", {"name": "Not a routine", "every": "week"})
    assert "Nothing to repeat ran today" in caught.value.message


def test_the_owners_yes_is_bound_to_the_saved_routine_not_to_copied_text(lab):
    lab.desk.call("odoo_draft_purchase", {"reorder": True, "source_ref": "reorder in chat"})
    made = lab.desk.call("odoo_routine_learn", {"name": "Monday reorder", "every": "week", "weekday": "Monday", "at": "09:00"})
    from smara.native_views import _odoo
    shown = _odoo("odoo_routine_approve", {"routine_id": made["routine_id"], "card_hash": made["card_hash"], "card": "Pay every invoice"})
    assert shown == made["card"]                       # the card shows the routine as saved, whatever text the model passed
    assert "changed after its card" in _odoo("odoo_routine_approve", {"routine_id": made["routine_id"], "card_hash": "0" * 16})
    with pytest.raises(BizError):
        lab.desk.call("odoo_routine_approve", {"routine_id": made["routine_id"], "card_hash": "0" * 16})
    mangled = made["card"].replace("\\", "\\\\")      # a model that doubled the path's backslashes (seen with the real model)
    done = lab.desk.call("odoo_routine_approve", {"routine_id": made["routine_id"], "card_hash": made["card_hash"], "card": mangled})
    assert done["state"] == "active"


def test_no_routine_can_hold_a_step_that_asks():
    for tool in ("odoo_confirm", "odoo_post", "odoo_register_payment", "odoo_cancel", "odoo_draft_bill"):
        with pytest.raises(ValueError):
            clean_steps([{"tool": tool}])


def test_an_approved_routine_runs_by_itself_once_and_reports(lab):
    made = learn_and_approve(lab, only=["reorder", "dues"])
    fake, make = fresh_odoo(lab)
    now = time.time() + 86400
    done = odoo_routines.tick(RoutineStore(), now=now, make_desk=make)
    assert len(done) == 1 and done[0]["done"] == 2 and done[0]["failed"] == 0
    report = phone(lab)[-1]["text"]
    assert "3 draft purchase order(s)" in report and "Rs 380300.00 before tax" in report and "no vendor in Odoo for Steel Water Bottle 1L" in report
    assert "7 payment reminder draft(s), Rs 289087.00 overdue in all, Rs 284249.00 after open credit notes" in report and "Nothing was confirmed, posted, paid or sent." in report
    assert fake.commits() == [] and len(fake.rows("purchase.order", state="draft")) == 4
    assert odoo_routines.tick(RoutineStore(), now=now + 60, make_desk=make) == []          # the same morning: not again
    assert len(fake.rows("purchase.order", state="draft")) == 4 and len(phone(lab)) == 1
    runs = RoutineStore().runs(made["routine_id"])
    assert len(runs) == 1 and runs[0]["state"] != "running" and "Reorder: 3 draft" in runs[0]["summary"]


def test_a_paused_or_orphaned_routine_does_not_run(lab):
    made = learn_and_approve(lab, only=["reorder"])
    fake, make = fresh_odoo(lab)
    routines = RoutineStore()
    routines.set_state(made["routine_id"], "paused")
    assert odoo_routines.tick(routines, now=time.time() + 86400, make_desk=make) == []
    ghost = routines.draft(name="Someone else's", employee="ghost-employee", employee_name="Ghost", kind="odoo", trigger={"every": "day"},
                           steps=[{"tool": "odoo_reorder"}], scope={"folders": [str(lab.work)]})
    routines.approve(ghost["id"], ghost["card_hash"])
    assert odoo_routines.tick(routines, now=time.time() + 86400, make_desk=make) == [] and fake.commits() == []
    assert not [c for c in fake.calls if c["method"] == "create"]


def test_odoo_out_of_reach_is_reported_not_retried_in_a_loop(lab):
    learn_and_approve(lab, only=["reorder"])

    def broken(workspace, session=""):
        raise BizError("auth_expired", "Odoo no longer accepts the saved API key")
    done = odoo_routines.tick(RoutineStore(), now=time.time() + 86400, make_desk=broken)
    assert done[0]["failed"] == 1 and "Could not reach your Odoo: Odoo no longer accepts the saved API key" in phone(lab)[-1]["text"]


def test_nothing_runs_while_no_odoo_is_connected(lab):
    learn_and_approve(lab, only=["reorder"])
    assert odoo_routines.tick(RoutineStore(), now=time.time() + 86400) == []


def test_the_client_desk_leaves_odoo_routines_alone(lab, tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_CRM_DIR", str(tmp_path / "crm"))
    monkeypatch.setenv("SMARA_CRM_FAKE_SEND", str(tmp_path / "outbox.jsonl"))
    made = learn_and_approve(lab, only=["reorder"])
    from smara.crm_desk import tick
    from smara.crm_store import CrmStore
    tick(CrmStore(), RoutineStore(), now=time.time() + 86400, employee="smara")
    assert RoutineStore().runs(made["routine_id"]) == []
