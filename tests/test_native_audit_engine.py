"""The Activity log against the real engine: a shell command and the owner's answer to its card must both be recorded.

Uses the scripted-model harness (tests/scripted_engine.py) and a made-up folder; skipped where there is no built engine
or no harness.
"""
from __future__ import annotations

import pytest

se = pytest.importorskip("scripted_engine")
pytestmark = pytest.mark.skipif(not se.runnable(), reason="needs Windows and the built smara-native.exe (set SMARA_NATIVE_BINARY)")


def test_commands_and_the_owners_answers_reach_the_activity_log(tmp_path):
    from smara import agent_audit
    project = tmp_path / "user" / "Projects" / "shop"
    project.mkdir(parents=True)
    (project / "keep.txt").write_text("keep me")
    model = se.ScriptedModel([
        [("exec_command", {"cmd": "Get-ChildItem . | Select-Object -First 3"})],               # runs inside the sandbox, no card
        [("exec_command", {"cmd": "del keep.txt"})],                                             # needs a card; the owner declines
        "done",
    ])
    with se.Engine(tmp_path, model) as engine:
        assert engine.say("List my folder, then clean it up.")["status"] == "completed"
        audit_dir = engine.audit_dir
    assert (project / "keep.txt").exists()
    import os
    old = os.environ.get("SMARA_AUDIT_DIR")
    os.environ["SMARA_AUDIT_DIR"] = str(audit_dir)
    try:
        rows = list(reversed(agent_audit.entries(None, 200)))
    finally:
        if old is None:
            os.environ.pop("SMARA_AUDIT_DIR")
        else:
            os.environ["SMARA_AUDIT_DIR"] = old
    commands = [r["target"] for r in rows if r["kind"] == "command"]
    assert any("Get-ChildItem" in c for c in commands), rows
    answers = [(r["target"], r["action"]) for r in rows if r["kind"] == "approval"]
    assert ("command", "declined") in answers, rows
