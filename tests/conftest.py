"""Every test runs against made-up Smara folders, never the ones of the person whose PC this is.

Smara keeps its settings, chats, keys, activity log, client book, routines and file copies under %APPDATA%\\Smara, and the phone
link under SMARA_BRIDGE_HOME. Until 25 Dec 2026 a test that forgot to point these elsewhere wrote into the real ones. They are
set here before any Smara module is imported, so a test has to do nothing to be safe. A test may still set its own.
"""
import atexit
import os
import shutil
import tempfile
from pathlib import Path

os.environ.setdefault("SMARA_TESTS_REAL_APPDATA", os.environ.get("APPDATA", ""))
_home = Path(tempfile.mkdtemp(prefix="smara-tests-"))
atexit.register(shutil.rmtree, _home, ignore_errors=True)
os.environ["APPDATA"] = str(_home / "Roaming")
os.environ["SMARA_BRIDGE_HOME"] = str(_home / "bridge")
os.environ["SMARA_DOCUMENTS_DIR"] = str(_home / "Documents")   # a new person's first project is made in Documents
(_home / "Roaming").mkdir()
for _name in ("SMARA_DESKTOP_STATE", "SMARA_DESKTOP_CREDENTIALS", "SMARA_AUDIT_DIR", "SMARA_NATIVE_HOME", "SMARA_CONNECTORS_FILE",
              "SMARA_CRM_DIR", "SMARA_ROUTINES_DB", "SMARA_CRM_FAKE_SEND", "SMARA_CRM_FAKE_REPORT"):
    os.environ.pop(_name, None)        # a developer's own setting must not aim the tests at real data


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_wait_for_switch_to_auto(monkeypatch):
    """Nobody presses Switch to Auto in a test: a step that Look only stops is refused at once (tests that wait set their own)."""
    from smara import native_browser_control
    monkeypatch.setattr(native_browser_control, "LOOK_ONLY_WAIT_S", 0)
