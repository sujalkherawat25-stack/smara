"""Hire page: ready-made employees with locked rules and only the tools their job needs. Synthetic settings only."""
import json

import pytest

from smara import native_goal_runtime, native_goals, native_hire, native_team
from smara import native_management as management
from smara import native_profiles
from smara.native_goals import GoalStore


@pytest.fixture
def setup(tmp_path, monkeypatch):
    state = tmp_path / "desktop.json"
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(state))
    monkeypatch.setenv("SMARA_DESKTOP_CREDENTIALS", str(tmp_path / "credentials.json"))
    monkeypatch.delenv("SMARA_NATIVE_HOME", raising=False)
    monkeypatch.setattr(management, "protect", lambda value: "synthetic-protected:" + value)
    monkeypatch.setattr(native_profiles, "unprotect", lambda value: value.removeprefix("synthetic-protected:"))
    state.write_text(json.dumps({"workspace": str(tmp_path)}))
    return tmp_path


def roster():
    return management.manage({"operation": "bootstrap"})["agents"]["roster"]


def member(template):
    return next(a for a in roster() if a.get("template") == template)


def test_the_page_lists_departments_and_shows_who_is_already_on_the_team(setup):
    page = management.manage({"operation": "hire", "action": "list"})["hire"]
    by_id = {e["id"]: e for e in page["employees"]}
    assert {d["id"] for d in page["departments"]} >= {"sales", "support", "operations", "people"}
    assert by_id["kiran"]["on_team"] and not by_id["priya"]["on_team"]
    assert by_id["priya"]["tested_jobs"] and "job" not in by_id["priya"]          # the page shows duties, not the prompt
    assert all(e["locked_rules"] == list(native_hire.LOCKED) for e in page["employees"])


def test_hiring_keeps_the_locked_rules_the_kept_habits_and_the_owners_own(setup):
    entry = native_hire.BY_ID["ravi"]
    management.manage({"operation": "hire", "action": "hire", "template": "ravi", "name": "Ravi",
                       "keep_rules": entry["rules"][:1], "own_rules": ["Reply before 7 pm", " ", "Reply before 7 pm"], "can_use": []})
    ravi = member("ravi")
    text = ravi["instructions"]
    assert all(rule in text for rule in native_hire.LOCKED)
    assert entry["rules"][0] in text and entry["rules"][1] not in text
    assert text.count("Reply before 7 pm") == 1 and ravi["can_use"] == [] and ravi["role"] == "Customer support"
    page = management.manage({"operation": "hire", "action": "list"})["hire"]
    assert next(e for e in page["employees"] if e["id"] == "ravi")["member_name"] == "Ravi"


@pytest.mark.parametrize("request_, problem", [
    ({"template": "ravi"}, "already"),                        # hired twice
    ({"template": "kiran"}, "already on your team"),           # built in
    ({"template": "isha", "name": "Kiran"}, "already someone called Kiran"),
    ({"template": "isha", "can_use": ["bank"]}, "Unknown tool"),
    ({"template": "nobody"}, "not on the Hire page"),
])
def test_what_cannot_be_hired_says_why(setup, request_, problem):
    management.manage({"operation": "hire", "action": "hire", "template": "ravi"})
    with pytest.raises(ValueError, match=problem):
        management.manage({"operation": "hire", "action": "hire", **request_})


def test_tools_left_out_are_switched_off_in_chats_and_jobs_and_old_employees_keep_everything(setup):
    management.manage({"operation": "hire", "action": "hire", "template": "priya"})
    priya = member("priya")
    assert priya["engine_config"] == {"mcp_servers.smara_browser.enabled": False, "mcp_servers.smara_computer.enabled": False,
                                      "mcp_servers.smara_video.enabled": False}
    kiran = next(a for a in roster() if a["id"] == "kiran")
    assert kiran["engine_config"] == {} and native_hire.engine_config({"id": "smara", "can_use": []}) == {}
    options = native_goal_runtime.employee_tool_options({"agent_id": priya["id"]})
    assert "mcp_servers.smara_computer.enabled=false" in options and options.count("-c") == 3
    earlier = ["-c", "mcp_servers.smara_browser.enabled=true", "-c", "model=x", "--flag"]
    assert native_goal_runtime.without_settings(earlier, options) == ["-c", "model=x", "--flag", *options]
    assert native_goal_runtime.employee_tool_options({"agent_id": "kiran"}) == []


def test_a_job_handed_to_a_files_only_employee_gets_no_screen(setup, monkeypatch):
    management.manage({"operation": "hire", "action": "hire", "template": "isha"})
    store = GoalStore()
    monkeypatch.setattr(native_goals, "operate", lambda req: store.get(store.action(req)) if req["action"] == "create" else {})
    monkeypatch.setattr("smara.native_management.preferences", lambda: {"workspace": str(setup), "active_model": "synthetic"})
    monkeypatch.delenv("SMARA_TASK_ID", raising=False)
    isha = native_team.call("team_delegate", {"employee": "Isha", "task": "Reorder list"}, str(setup))
    kiran = native_team.call("team_delegate", {"employee": "Kiran", "task": "GST summary"}, str(setup))
    assert store.get(isha["task_id"])["spec"]["use_apps"] is False
    assert store.get(kiran["task_id"])["spec"]["use_apps"] is True


def test_rules_and_tools_can_be_changed_later_and_the_locked_rules_stay(setup):
    management.manage({"operation": "hire", "action": "hire", "template": "neha"})
    neha = member("neha")
    management.manage({"operation": "hire", "action": "set_rules", "agent_id": neha["id"], "can_use": ["browser"],
                       "rules": ["Pay day is the 7th", native_hire.LOCKED[0]]})
    neha = member("neha")
    assert neha["can_use"] == ["browser"] and "mcp_servers.smara_browser.enabled" not in neha["engine_config"]
    assert neha["instructions"].count(native_hire.LOCKED[0]) == 1 and "Pay day is the 7th" in neha["instructions"]
    with pytest.raises(ValueError, match="manager"):
        management.manage({"operation": "hire", "action": "set_rules", "agent_id": "smara", "can_use": []})


def test_smara_can_hire_a_ready_made_employee_by_template(setup):
    listed = native_team.call("team_list", {})
    assert any(item["template"] == "isha" for item in listed["can_hire"])
    hired = native_team.call("team_hire", {"template": "isha", "name": "Isha"})["hired"]
    assert hired["role"] == "Stock and purchase" and native_hire.LOCKED[0] in hired["rules"]
    assert not any(item["template"] == "isha" for item in native_team.call("team_list", {})["can_hire"])


def test_every_job_fits_with_all_its_rules():
    for entry in native_hire.CATALOG:
        if entry.get("built_in"):
            continue
        from smara.native_team import join_rules
        text = join_rules(entry["job"], native_hire.rules_for(entry, None, ["x" * 199] * 3))
        assert len(text) <= 2000, entry["id"]
