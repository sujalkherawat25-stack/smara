"""A test that sets nothing up must still not reach the real Smara folders (they held 220 made-up log entries by 25 Dec 2026)."""
import os
import tempfile
from pathlib import Path

from smara import agent_audit, crm_store, native_connectors, native_profiles, native_routines


def test_nothing_points_at_the_real_folders():
    made_up = Path(tempfile.gettempdir()).resolve()
    real = os.environ.get("SMARA_TESTS_REAL_APPDATA", "")
    for path in (agent_audit.audit_dir(), native_profiles.state_path(), native_connectors.store_path(), Path(os.environ["SMARA_BRIDGE_HOME"]),
                 crm_store.root(), native_routines.store_path()):
        assert made_up in path.resolve().parents, path
        if real:
            assert not path.resolve().is_relative_to(Path(real).resolve() / "Smara")
