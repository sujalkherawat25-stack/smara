"""Three weeks of the made-up CA firm's client desk on a fake clock (tests/evals/full_enterprise_Suite/simulate_ca_desk.py): every
check of the simulation must pass. No model; messages and reports go to files."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent / "evals" / "full_enterprise_Suite" / "simulate_ca_desk.py"


def test_three_weeks_of_the_client_desk(tmp_path, monkeypatch):
    for name in ("SMARA_DESKTOP_STATE", "SMARA_DESKTOP_CREDENTIALS", "SMARA_CRM_DIR", "SMARA_ROUTINES_DB", "SMARA_AUDIT_DIR",
                 "SMARA_CRM_FAKE_SEND", "SMARA_CRM_FAKE_REPORT", "SMARA_BRIDGE_HOME"):
        monkeypatch.setenv(name, "")              # restored after the test; simulate() sets its own
    spec = importlib.util.spec_from_file_location("simulate_ca_desk", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.simulate(tmp_path / "sim")
    failed = [f"{c['day']}: {c['name']} ({c['detail'][:200]})" for c in result["checks"] if not c["ok"]]
    assert not failed, "\n".join(failed)
    assert len(result["checks"]) >= 50
