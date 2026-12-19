"""deploy/release.sh puts the previous version back by itself when the new one does not become healthy or fails the release
check, and keeps .env naming the version that really runs. Run with stand-in docker/sudo/tar commands: nothing is built,
started or stopped."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

RELEASE = Path(__file__).resolve().parents[1] / "deploy" / "release.sh"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="needs bash")

DOCKER = r"""#!/usr/bin/env bash
echo "SMARA_VERSION=${SMARA_VERSION:-} docker $*" >> "$STUB_LOG"
case "$1" in
  inspect) if [[ "$*" == *Config.Image* ]]; then echo "smara-app:$PREV_TAG"; else cat "$STUB_STATE/health"; fi ;;
  compose) if [[ "$*" == *--no-build* ]]; then echo healthy > "$STUB_STATE/health"; else echo "$NEW_HEALTH" > "$STUB_STATE/health"; fi ;;
  exec) exit "${CHECK_EXIT:-0}" ;;
  images) echo "$PREV_TAG" ;;
  ps) echo "smara_app smara-app:new22222 Up (healthy)" ;;
esac
exit 0
"""


def release(tmp_path, *, new_health="healthy", check_exit=0, extra_env=None):
    root = tmp_path / "smara"
    (root / "deploy").mkdir(parents=True)
    (root / "secrets").mkdir()
    (root / "secrets" / "vault_master_key").write_text("k")
    shutil.copy(RELEASE, root / "deploy" / "release.sh")
    (root / ".env").write_text("POSTGRES_PASSWORD=x\nSMARA_VERSION=old11111\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in {"docker": DOCKER, "sudo": "#!/usr/bin/env bash\nexit 0\n", "tar": "#!/usr/bin/env bash\nexit 0\n",
                       "sleep": "#!/usr/bin/env bash\nexit 0\n", "curl": "#!/usr/bin/env bash\necho '{}'\n",
                       "df": "#!/usr/bin/env bash\necho disk\n"}.items():
        (bin_ / name).write_text(body, newline="\n")
        (bin_ / name).chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    (state / "health").write_text("healthy")
    log = tmp_path / "docker.log"
    tarball = tmp_path / "src.tar.gz"
    tarball.write_text("x")
    env = {**os.environ, "PATH": f"{bin_.as_posix()}{os.pathsep}{os.environ['PATH']}", "STUB_LOG": log.as_posix(),
           "STUB_STATE": state.as_posix(), "PREV_TAG": "old11111", "NEW_HEALTH": new_health, "CHECK_EXIT": str(check_exit),
           **(extra_env or {})}
    env.pop("RELEASE_COPY", None)
    done = subprocess.run([BASH, (root / "deploy" / "release.sh").as_posix(), tarball.as_posix(), "new22222"], env=env,
                          capture_output=True, text=True, timeout=120)
    calls = log.read_text().splitlines() if log.exists() else []
    return done, calls, (root / ".env").read_text()


def rollbacks(calls):
    return [c for c in calls if "--no-build" in c]


def test_a_release_that_passes_its_check_stays_and_is_recorded(tmp_path):
    done, calls, env = release(tmp_path)
    assert done.returncode == 0, done.stderr
    assert any("docker exec" in c and "src.release_check" in c for c in calls)
    assert not rollbacks(calls) and "SMARA_VERSION=new22222" in env


def test_a_failed_release_check_puts_the_previous_version_back(tmp_path):
    done, calls, env = release(tmp_path, check_exit=1)
    assert done.returncode == 1
    back = rollbacks(calls)
    assert len(back) == 1 and back[0].startswith("SMARA_VERSION=old11111 ")
    assert "ROLLED BACK" in done.stderr and "SMARA_VERSION=old11111" in env      # .env still names what runs


def test_a_version_that_never_becomes_healthy_is_rolled_back_too(tmp_path):
    done, calls, env = release(tmp_path, new_health="unhealthy")
    assert done.returncode == 1 and len(rollbacks(calls)) == 1
    assert not any("src.release_check" in c for c in calls)


def test_rollback_can_be_turned_off(tmp_path):
    done, calls, env = release(tmp_path, check_exit=1, extra_env={"NO_ROLLBACK": "1"})
    assert done.returncode == 1 and not rollbacks(calls) and "NOT rolled back" in done.stderr


def test_the_check_can_be_skipped_on_purpose(tmp_path):
    done, calls, env = release(tmp_path, check_exit=1, extra_env={"SKIP_RELEASE_CHECK": "1"})
    assert done.returncode == 0 and not any("src.release_check" in c for c in calls)
