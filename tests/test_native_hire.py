"""Hire page: ready-made employees with locked rules and only the tools their job needs. Synthetic settings only."""
import json

import pytest

from smara import native_goal_runtime, native_goals, native_hire, native_skills, native_team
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
                                      "mcp_servers.smara_video.enabled": False,
                                      "mcp_servers.smara_team.disabled_tools": list(native_hire.HANDS_ON)}
    kiran = next(a for a in roster() if a["id"] == "kiran")
    assert kiran["engine_config"] == {} and native_hire.engine_config({"id": "smara", "can_use": []}) == {}
    options = native_goal_runtime.employee_tool_options({"agent_id": priya["id"]})
    assert "mcp_servers.smara_computer.enabled=false" in options and options.count("-c") == 4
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


def test_a_job_from_a_chat_has_smaras_own_browser_and_a_recurring_one_does_not(setup, monkeypatch):
    """Through the same create step the app uses: it once replaced the job's choices with the project's (2 Jan 2027)."""
    store, folder = GoalStore(), setup / "project"
    folder.mkdir()
    management.manage({"operation": "hire", "action": "hire", "template": "isha"})
    management.manage({"operation": "add_project", "workspace": str(folder), "label": "Shop"})
    real = native_goals.operate
    monkeypatch.setattr(native_goals, "operate", lambda req: {} if req["action"] == "start_service" else real(req))
    monkeypatch.setattr(native_profiles, "load_profiles", lambda *a, **k: ([{"id": "synthetic"}], None, None))
    prefs = management.preferences
    monkeypatch.setattr("smara.native_management.preferences", lambda: {**prefs(), "workspace": str(folder), "active_model": "synthetic"})
    monkeypatch.setenv("SMARA_AGENT_SKILLS_DIR", str(setup / "skills"))
    monkeypatch.delenv("SMARA_TASK_ID", raising=False)

    def sites(employee="Kiran"):
        made = native_team.call("team_delegate", {"employee": employee, "task": "Look it up"}, str(folder))
        return store.get(made["task_id"])["spec"]["browser_origins"], made["task_id"]
    assert sites("Isha")[0] == []                       # files only on the Hire page
    found, mine = sites()
    assert found == ["*"]
    native_skills.save("kiran", {"name": "Look up prices", "when_to_use": "Prices are asked for", "steps": ["Open the site"]})
    run = native_skills.manage({"action": "run_skill", "agent_id": "kiran", "name": "Look up prices"})
    assert store.get(run["task_id"])["spec"]["browser_origins"] == ["*"]
    # Handed over by another job: only what that job has. A recurring one never has it (native_background).
    alone = store.action({"action": "create", "workspace": str(folder), "objective": "Every morning", "success_criteria": "Done",
                          "agent_id": "kiran", "profile_id": "synthetic", "sandbox": "read-only"})
    for caller, expected in ((mine, ["*"]), (alone, [])):
        monkeypatch.setenv("SMARA_TASK_ID", caller)
        assert sites()[0] == expected
    # The sites the owner listed for the project stay the limit.
    monkeypatch.delenv("SMARA_TASK_ID")
    management.manage({"operation": "save_project_options", "workspace": str(folder), "options": {"browser_origins": ["https://example.com"]}})
    assert sites()[0] == ["https://example.com"]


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
    assert hired["role"] == "Stock, purchase and production" and native_hire.LOCKED[0] in hired["rules"]
    assert not any(item["template"] == "isha" for item in native_team.call("team_list", {})["can_hire"])


def test_every_job_fits_with_all_its_rules():
    for entry in native_hire.CATALOG:
        if entry.get("built_in"):
            continue
        from smara.native_team import join_rules
        text = join_rules(entry["job"], native_hire.rules_for(entry, None, ["x" * 199] * 3))
        assert len(text) <= 2000, entry["id"]


def test_editing_a_name_or_job_keeps_the_tool_limits(setup):
    management.manage({"operation": "hire", "action": "hire", "template": "priya"})
    priya = member("priya")
    edit = {k: priya[k] for k in ("id", "name", "role", "icon", "instructions", "preset")}          # what the edit window sends
    management.manage({"operation": "agents", "action": "save", "agent": {**edit, "name": "Priya S"}})
    after = member("priya")
    assert after["name"] == "Priya S" and after["can_use"] == [] and after["engine_config"] == priya["engine_config"] != {}


def test_a_limited_employee_cannot_pass_work_to_someone_stronger_but_an_unlimited_one_can(setup):
    management.manage({"operation": "hire", "action": "hire", "template": "ravi", "can_use": ["browser"]})
    off = member("ravi")["engine_config"]["mcp_servers.smara_team.disabled_tools"]
    names = {t["name"] for t in native_team.TOOLS}
    assert {"team_delegate", "job_plan", "team_routine", "team_hire"} <= set(off) <= names and "team_list" not in off
    everything = native_hire.engine_config({"id": "x", "can_use": list(native_hire.CAPABILITIES)})
    assert everything == {}


def test_connected_apps_are_given_only_when_chosen(setup, monkeypatch):
    from smara import native_connectors
    monkeypatch.setattr(native_connectors, "_load", lambda: [
        {"id": "books", "kind": "http", "url": "https://books.example/mcp"}, {"id": "local", "kind": "stdio", "command": "tool.exe"},
        {"id": "off", "kind": "http", "url": "https://off.example/mcp", "enabled": False}])
    config = native_hire.engine_config({"id": "x", "can_use": ["browser"]})
    assert config["mcp_servers.conn_books.enabled"] is False and config["mcp_servers.conn_books.url"] == "https://books.example/mcp"
    assert config["mcp_servers.conn_local.enabled"] is False and config["mcp_servers.conn_local.command"] == "tool.exe"
    assert not any("conn_off" in key for key in config)
    assert not any("conn_" in key for key in native_hire.engine_config({"id": "x", "can_use": ["accounts"]}))


def test_a_job_of_someone_let_go_or_an_unreadable_team_gets_no_extra_tools(setup, monkeypatch):
    options = native_goal_runtime.employee_tool_options({"agent_id": "gone-123"})
    assert {"mcp_servers.smara_browser.enabled=false", "mcp_servers.smara_computer.enabled=false"} <= set(options)

    def broken(_path):
        raise ValueError("damaged file")
    monkeypatch.setattr(native_profiles, "read_object", broken)
    monkeypatch.setattr("smara.native_connectors._load", lambda: [])
    assert native_goal_runtime.employee_tool_options({"agent_id": "kiran"}) == options


def test_many_remembered_rules_never_push_out_a_locked_one(setup, monkeypatch):
    management.manage({"operation": "hire", "action": "hire", "template": "ravi"})
    monkeypatch.setattr(native_team, "MAX_RULES", 9)
    monkeypatch.setattr(native_team, "_employee_view", lambda agent: agent)
    for i in range(12):
        native_team.call("team_remember", {"employee": "Ravi", "rule": f"R{i}"}, str(setup))
    text = member("ravi")["instructions"]
    assert all(rule in text for rule in native_hire.LOCKED) and "R11" in text and "- R0\n" not in text + "\n"


def test_the_approval_card_describes_the_same_ready_made_employees():
    """askCard.ts names who is being hired; it must match the catalogue, and nobody in it may get extra tools without the card saying so."""
    from pathlib import Path
    source = (Path(__file__).parents[1] / "apps/desktop/src/askCard.ts").read_text(encoding="utf-8")
    block = source.split("READY_MADE", 1)[1].split("};", 1)[0]
    hireable = [e for e in native_hire.CATALOG if not e.get("built_in")]
    for e in hireable:
        assert f'{e["id"]}: {{ name: "{e["name"]}", role: "{e["role"]}", does: "{e["pitch"]}" }}' in block, e["id"]
        uses = source.split("READY_USES", 1)[1].split("};", 1)[0]
        if e["can_use"]:     # only connected apps so far, and the card says so
            assert e["can_use"] == ["accounts"] and f'{e["id"]}: "Can use your connected apps' in uses, "say on the card what else they can use"
        else:
            assert f'{e["id"]}:' not in uses
    assert block.count("name:") == len(hireable) + 1      # + the type


def test_smara_is_told_to_hand_salary_work_to_the_ready_made_employee_for_it():
    from smara.native_agents import MANAGER_INSTRUCTIONS
    neha = native_hire.BY_ID["neha"]
    assert neha["role"] == "Attendance and salary" and not neha.get("built_in")
    delegate = next(t for t in native_team.TOOLS if t["name"] == "team_delegate")["description"]
    for text in (MANAGER_INSTRUCTIONS, delegate):
        assert "attendance and salary" in text and "template neha" in text
    assert "says no" in MANAGER_INSTRUCTIONS and "before paying" in MANAGER_INSTRUCTIONS
