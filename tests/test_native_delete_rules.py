"""Every delete command the PC agent runs asks the owner first, even inside the project folder."""
import json
import subprocess

import pytest

from smara import native_delete_rules, native_prompt
from smara.native_provider import ChatEndpoint, ResponsesAdapter
from smara.native_runtime import launch_options, native_binary

DELETES = (["Remove-Item", "report.xlsx"], ["remove-item", "x", "-Recurse"], ["rm", "-r", "old"], ["del", "a.txt"],
           ["rd", "/s", "/q", "x"], ["ri", "a"], ["erase", "a"], ["schtasks", "/Delete", "/TN", "x"], ["schtasks", "/delete", "/tn", "x"],
           ["git", "rm", "a"], ["git", "clean", "-fd"], ["reg", "delete", "HKCU\\Software\\x"], ["Clear-RecycleBin"],
           ["Unregister-ScheduledTask", "x"], ["winget", "uninstall", "x"], ["Clear-Content", "a.txt"])
SAFE = (["Get-ChildItem"], ["git", "status"], ["schtasks", "/query"], ["Copy-Item", "a", "b"], ["New-Item", "a"])


def test_launching_the_pc_agent_writes_the_delete_rules(tmp_path, monkeypatch):
    from smara import native_connectors
    monkeypatch.setattr(native_connectors, "state_path", lambda: tmp_path / "state.json")      # never the owner's real connectors
    home = tmp_path / "smara-home"
    launch_options(ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "custom", "")), home=home, workspace=tmp_path)
    rules = home / "rules" / native_delete_rules.RULES_NAME
    assert rules.read_text(encoding="utf-8") == native_delete_rules.rules_text()
    rules.write_text("# emptied", encoding="utf-8")                              # an edited copy does not last
    native_delete_rules.write(home)
    assert rules.read_text(encoding="utf-8") == native_delete_rules.rules_text()


def test_the_prompt_tells_the_agent_to_ask_before_any_delete():
    assert "Deleting anything" in native_prompt.BASE_PROMPT and "owner's OK first" in native_prompt.BASE_PROMPT
    assert len(native_prompt.BASE_PROMPT) < 5000


def _binary():
    try:
        return native_binary()
    except RuntimeError:
        return None


@pytest.mark.skipif(_binary() is None, reason="the native runtime is not built here")
def test_the_real_runtime_asks_for_every_delete_and_not_for_other_commands(tmp_path):
    rules = native_delete_rules.write(tmp_path)
    for command in DELETES + SAFE:
        out = subprocess.run([str(_binary()), "execpolicy", "check", "--rules", str(rules), *command],
                             capture_output=True, text=True, timeout=60)
        decision = json.loads(out.stdout).get("decision")
        assert decision == ("prompt" if command in DELETES else None), (command, out.stdout)
