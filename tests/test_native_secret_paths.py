"""Commands the agent runs stay out of key and credential folders (the engine's own sandbox enforces it)."""
import json
import os
import subprocess
import sys

import pytest

from smara import native_secret_paths as secrets
from smara.native_provider import ChatEndpoint, ResponsesAdapter
from smara.native_runtime import launch_options, native_binary


@pytest.fixture()
def fake_pc(tmp_path, monkeypatch):
    """A pretend user folder with a few secret places in it; nothing of the real PC is touched."""
    home = tmp_path / "user"
    for folder in (".ssh", ".aws", ".kube", "AppData/Roaming/Smara", "AppData/Local/Google/Chrome/User Data"):
        (home / folder).mkdir(parents=True)
    (home / "AppData/Roaming/Smara/credentials.json").write_text("{}")
    monkeypatch.setattr(secrets.Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("APPDATA", str(home / "AppData/Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData/Local"))
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(home / "AppData/Roaming/Smara/desktop.json"))
    monkeypatch.delenv("SMARA_DESKTOP_CREDENTIALS", raising=False)
    return home


def names(paths, home):
    return {os.path.relpath(path, home).replace("\\", "/") for path in paths}


def test_the_secret_places_that_exist_are_denied_and_missing_ones_are_skipped(fake_pc):
    found = names(secrets.denied_paths(), fake_pc)
    assert {".ssh", ".aws", ".kube", "AppData/Roaming/Smara/credentials.json", "AppData/Local/Google/Chrome/User Data"} <= found
    assert ".gnupg" not in found and ".azure" not in found                 # absent here: listing one would stop the engine's file helper
    assert len(found) == len(secrets.denied_paths())


def test_smaras_own_browser_profile_is_denied_when_it_exists(fake_pc, tmp_path):
    runtime = tmp_path / "runtime"
    (runtime / "playwright-profile").mkdir(parents=True)
    assert "playwright-profile" in {path.name for path in secrets.denied_paths(runtime)}


def test_flags_pick_the_profile_and_never_set_a_legacy_sandbox_mode(fake_pc):
    flags = secrets.profile_flags(":workspace")
    assert flags[:2] == ["-c", 'default_permissions="smara"']
    rules = flags[3]
    assert rules.startswith('permissions.smara={extends = ":workspace", filesystem = {')
    assert rules.count(' = "deny"') == len(secrets.denied_paths())
    assert not any("sandbox_mode" in flag for flag in flags)
    assert secrets.profile_flags(":read-only")[3].startswith('permissions.smara={extends = ":read-only"')
    with pytest.raises(ValueError):
        secrets.profile_flags(":danger-full-access")


def test_a_message_that_names_a_mode_keeps_the_launch_profile():
    for policy, profile in (("workspaceWrite", "smara"), ("readOnly", "smara_look")):
        message = {"id": 1, "method": "turn/start", "params": {"threadId": "t", "approvalPolicy": "untrusted", "sandboxPolicy": {"type": policy}}}
        assert secrets.keep_profile(message)
        assert message["params"] == {"threadId": "t", "approvalPolicy": "untrusted", "permissions": profile}
    hello = {"id": 1, "method": "initialize", "params": {"clientInfo": {}, "capabilities": None}}
    assert secrets.keep_profile(hello) and hello["params"]["capabilities"] == {"experimentalApi": True}
    # The owner's own terminal and messages without a mode go through untouched.
    for other in ({"method": "command/exec", "params": {"sandboxPolicy": {"type": "workspaceWrite"}}}, {"method": "turn/start", "params": {"threadId": "t"}},
                  {"method": "initialized"}, {"id": 4, "result": {}}):
        before = json.dumps(other)
        assert not secrets.keep_profile(other) and json.dumps(other) == before


def test_a_path_with_a_backslash_or_quote_stays_one_valid_toml_string(fake_pc):
    tomllib = pytest.importorskip("tomllib")
    flags = secrets.profile_flags()
    parsed = tomllib.loads(flags[3])
    rules = parsed["permissions"]["smara"]["filesystem"]
    assert {path for path, access in rules.items() if access == "deny"} == {str(path) for path in secrets.denied_paths()}
    assert {path for path, access in rules.items() if access == "read"} == {str(path) for path in secrets.read_only_paths()}


def test_smaras_own_folders_are_read_only_and_missing_ones_are_skipped(fake_pc):
    (fake_pc / "AppData/Local/Smara Desktop").mkdir()
    assert names(secrets.read_only_paths(), fake_pc) == {"AppData/Roaming/Smara", "AppData/Local/Smara Desktop"}


def test_a_store_copys_own_folder_is_covered_too(fake_pc):
    private = "AppData/Local/Packages/someone.smara_abc/LocalCache"
    for folder in ("Roaming/Smara", "Roaming/Other", "Local/Smara"):
        (fake_pc / private / folder).mkdir(parents=True)
    (fake_pc / private / "Roaming/Smara/credentials.json").write_text("{}")
    assert names(secrets.read_only_paths(), fake_pc) == {"AppData/Roaming/Smara", f"{private}/Roaming/Smara", f"{private}/Local/Smara"}
    assert f"{private}/Roaming/Smara/credentials.json" in names(secrets.denied_paths(), fake_pc)


def test_a_name_that_only_works_inside_a_store_app_is_replaced_by_the_real_folder(fake_pc, monkeypatch):
    usual, real = fake_pc / "AppData/Roaming/Smara", fake_pc / "AppData/Local/Packages/someone.smara_abc/LocalCache/Roaming/Smara"
    real.mkdir(parents=True)
    (real / "credentials.json").write_text("{}")
    plain = os.path.realpath
    monkeypatch.setattr(secrets.os.path, "realpath", lambda path, **k: plain(str(path).replace(str(usual), str(real)), **k))
    rules = secrets.profile_flags()[3]
    assert f'{json.dumps(str(real))} = "read"' in rules and f'{json.dumps(str(real / "credentials.json"))} = "deny"' in rules
    assert json.dumps(str(usual)) not in rules and json.dumps(str(usual / "credentials.json")) not in rules
    assert usual / "credentials.json" in secrets.denied_paths()             # the approval check still knows the usual name


def test_launch_options_use_the_profile_for_chats_and_a_read_only_one_for_scheduled_runs(fake_pc, tmp_path, monkeypatch):
    from smara import native_connectors
    monkeypatch.setattr(native_connectors, "state_path", lambda: tmp_path / "state.json")
    adapter = ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "custom", ""))
    try:
        chat, _ = launch_options(adapter, home=tmp_path / "home", workspace=tmp_path)
        scheduled, _ = launch_options(adapter, home=tmp_path / "home", workspace=tmp_path, read_only=True)
    finally:
        adapter.server.server_close()
        adapter.client.close()
    assert any(part.startswith('permissions.smara={extends = ":workspace"') for part in chat)
    assert any(part.startswith('permissions.smara={extends = ":read-only"') for part in scheduled)
    assert not any(part.startswith("sandbox_mode=") for part in chat + scheduled)


def test_no_thread_start_or_resume_carries_a_sandbox_that_would_replace_the_profile():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    app = (root / "apps/desktop/src/NativeApp.tsx").read_text(encoding="utf-8")
    assert 'sandbox: "workspace-write"' not in app
    goals = (root / "src/smara/native_goal_runtime.py").read_text(encoding="utf-8")
    assert '"sandbox": goal["spec"]["sandbox"]' not in goals


def _binary():
    try:
        return native_binary()
    except RuntimeError:
        return None


@pytest.mark.skipif(_binary() is None or os.name != "nt", reason="needs the built Windows runtime")
def test_the_real_sandbox_blocks_the_secret_and_keeps_the_workspace_working(tmp_path):
    secret = tmp_path / "secret"
    work = tmp_path / "work"
    secret.mkdir()
    work.mkdir()
    (secret / "key.txt").write_text("topsecret")
    (work / "ok.txt").write_text("hello")
    flags = ["-c", 'windows.sandbox="mxc"', "-c", "features.prefer_mxc=false", "-c", 'default_permissions="smara"',
             "-c", "permissions.smara={extends = \":workspace\", filesystem = {" + json.dumps(str(secret)) + ' = "deny"}}']
    env = dict(os.environ, CODEX_HOME=str(tmp_path / "home"))
    (tmp_path / "home").mkdir()

    def run(*command):
        return subprocess.run([str(_binary()), "sandbox", *flags, "--", *command], cwd=work, env=env, capture_output=True, text=True, timeout=120)

    blocked = run("cmd", "/c", "type", str(secret / "key.txt"))
    assert blocked.returncode != 0 and "topsecret" not in blocked.stdout
    assert "hello" in run("cmd", "/c", "type", "ok.txt").stdout
    written = run("cmd", "/c", "echo made> new.txt")
    assert written.returncode == 0 and (work / "new.txt").is_file()
