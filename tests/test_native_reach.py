"""What Smara can never control is said at once, and an edit's approval card names the files."""
import json

import pytest

from smara import computer_control as control
from smara import native_computer as nc
from smara.native_ask_policy import auto_answer
from smara.native_computer import Computer, grant_path
from smara.native_hosted import describe
from smara.native_views import ChangedFiles, _computer, files_line
from tests.test_native_computer import Fake


@pytest.fixture
def pc(tmp_path, monkeypatch):
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    return Computer(tmp_path, Fake()), tmp_path


def access_card(apps, identity=7):
    return {"id": identity, "method": "mcpServer/elicitation/request", "params": {
        "serverName": "smara_computer", "mode": "form", "requestedSchema": {"type": "object", "properties": {}},
        "message": 'Allow the smara_computer MCP server to run tool "computer_request_access"?',
        "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": {"apps": apps, "minutes": 30}}}}


@pytest.mark.parametrize("name", ["claude.exe", "Claude Desktop", "claude-desktop.exe", "Terminal", "Windows Terminal", "powershell",
                                  "cmd.exe", "alacritty.exe", "wezterm-gui.exe", "putty.exe", "ChatGPT", "bitwarden"])
def test_what_is_never_controlled_is_known_by_any_name(name):
    assert control.never_controlled(name)


def test_ordinary_apps_are_still_granted():
    for name in ("chrome", "Excel", "notepad", "telegram", "photoshop.exe", "code.exe"):
        assert not control.never_controlled(name)


def test_access_to_a_terminal_or_another_assistant_is_refused_and_nothing_is_granted(pc):
    computer, workspace = pc
    with pytest.raises(ValueError, match="never controls claude.exe, Windows Terminal.*Do not ask again"):
        computer.call("computer_request_access", {"apps": ["claude.exe", "Windows Terminal", "node"]})
    assert not grant_path(workspace).exists()


def test_a_mixed_request_grants_only_what_can_be_controlled(pc):
    computer, workspace = pc
    out = computer.call("computer_request_access", {"apps": ["notepad", "alacritty.exe"]})
    assert out["apps"] == ["Notepad"] and out["never_controlled"] == ["alacritty.exe"]
    assert nc.selected(workspace)["apps"] == ["notepad.exe"]
    card = _computer("computer_request_access", {"apps": ["notepad", "alacritty.exe"]})
    assert "Notepad" in card and "lacritty" not in card


@pytest.mark.parametrize("mode", ["normal", "ask"])
def test_a_request_that_can_only_be_refused_raises_no_card(mode):
    answer, kind = auto_answer(access_card(["claude.exe", "cmd.exe", "node"]), mode)
    assert answer["result"]["action"] == "accept" and kind == "access_that_cannot_be_given"
    assert auto_answer(access_card(["notepad"]), mode) is None          # a real request still asks
    assert auto_answer(access_card(["notepad", "claude.exe"]), mode) is None
    assert auto_answer(access_card([]), mode) is None


def test_an_empty_window_list_says_why(pc):
    computer, _ = pc
    computer.call("computer_request_access", {"apps": ["Excel"]})       # the fake screen has no Excel window
    out = computer.call("computer_windows", {})
    assert out["windows"] == [] and "Excel" in out["why_empty"] and "does not mean the screen is locked" in out["why_empty"]


def test_an_edit_approval_carries_the_files_it_will_change():
    changed = ChangedFiles()
    changed.add({"method": "item/started", "params": {"item": {"id": "call-1", "type": "fileChange", "changes": [
        {"path": r"C:\Users\a\video\reel.html", "kind": {"type": "update"}, "diff": "..."},
        {"path": r"C:\Users\a\old.txt", "kind": {"type": "delete"}, "diff": "..."},
        {"path": r"C:\Users\a\plan.md", "kind": {"type": "add"}, "diff": "..."}]}}})
    request = {"id": 1, "method": "item/fileChange/requestApproval", "params": {"itemId": "call-1", "reason": None}}
    assert changed.add(request) is True
    assert [row["kind"] for row in request["params"]["smara_files"]] == ["update", "delete", "add"]
    assert files_line(request["params"]["smara_files"]) == "DELETE old.txt, change reel.html, new plan.md"
    assert describe(request["method"], request["params"]) == "save these file changes: DELETE old.txt, change reel.html, new plan.md"
    assert "diff" not in json.dumps(request)
    unknown = {"id": 2, "method": "item/fileChange/requestApproval", "params": {"itemId": "other", "smara_files": [{"path": "planted"}]}}
    assert changed.add(unknown) is False and "smara_files" not in unknown["params"]
    assert describe(unknown["method"], unknown["params"]) == "change files in your project"
