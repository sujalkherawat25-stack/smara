"""Shared skills: the owner gives one employee's skill to another, or to everyone; each employee's own skill still comes first."""
from __future__ import annotations

import pytest

from smara import native_skills as s

GST = {"name": "Monthly GST summary", "when_to_use": "At the start of each month", "steps": ["Read Sales.csv", "Write GST summary.xlsx"]}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(tmp_path / "skills"))
    return tmp_path


def test_a_skill_given_to_one_employee_is_their_own_copy():
    s.save("kiran", GST)
    copy = s.share("kiran", "Monthly GST summary", "rohan")
    assert copy["version"] == 1 and copy["uses"] == 0
    assert s.find("rohan", "monthly gst summary")["steps"] == GST["steps"]
    s.save("rohan", {**GST, "steps": ["Read Sales.csv", "Write it as PDF"]})
    assert s.find("kiran", "Monthly GST summary")["steps"] == GST["steps"]     # Rohan's change stays with Rohan
    with pytest.raises(ValueError, match="already have"):
        s.share("kiran", "Monthly GST summary", "rohan")


def test_a_skill_shared_with_everyone_reaches_every_employee_and_a_correction_reaches_all():
    s.save("kiran", GST)
    s.share("kiran", "Monthly GST summary", "everyone")
    for who in ("kiran", "rohan", "isha"):
        found = s.find(who, "Monthly GST summary")
        assert found["shared"] is True and found["steps"] == GST["steps"]
    s.save("isha", {**GST, "steps": ["Read Sales.csv", "Check GSTINs", "Write GST summary.xlsx"], "change_note": "check GSTINs first"})
    assert s.find("rohan", "Monthly GST summary")["steps"][1] == "Check GSTINs"
    assert s.find("rohan", "Monthly GST summary")["version"] == 2
    assert [item["agent_name"] for item in s.learned({})] == ["Everyone"]


def test_an_employees_own_skill_comes_before_the_shared_one_and_forgetting_the_shared_one_leaves_it():
    s.save("rohan", {"name": "Monthly GST summary", "when_to_use": "Rohan's way", "steps": ["Rohan's step"]})
    s.save("kiran", GST)
    s.share("kiran", "Monthly GST summary", "everyone")
    assert s.find("rohan", "Monthly GST summary")["steps"] == ["Rohan's step"]
    assert s.find("kiran", "Monthly GST summary").get("shared") is True
    s.forget(s.SHARED, "Monthly GST summary")
    assert s.find("rohan", "Monthly GST summary")["steps"] == ["Rohan's step"]
    with pytest.raises(ValueError, match="No skill"):
        s.find("kiran", "Monthly GST summary")


def test_using_a_shared_skill_counts_on_the_shared_copy():
    s.save("kiran", GST)
    s.share("kiran", "Monthly GST summary", "everyone")
    s.record_use("rohan", s.find("rohan", "Monthly GST summary"))
    s.record_success("isha", "Monthly GST summary")
    shared = s.find("kiran", "Monthly GST summary")
    assert shared["uses"] == 1 and shared["successes"] == 1
    assert not (s.root() / "rohan").exists()                  # nothing was written as Rohan's own


def test_one_employee_cannot_forget_a_skill_the_whole_team_shares():
    s.save("kiran", GST)
    s.share("kiran", "Monthly GST summary", "everyone")
    with pytest.raises(ValueError, match="shared with the whole team"):
        s.forget("rohan", "Monthly GST summary")
    assert s.manage({"action": "forget_skill", "agent_id": s.SHARED, "name": "Monthly GST summary"}) == {"ok": True}
    with pytest.raises(ValueError, match="No skill"):
        s.find("rohan", "Monthly GST summary")
