"""The sandbox runner's /jobs folder: idle polling stays cheap however many old jobs there are, and old jobs get cleaned up."""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sandbox"))
import runner  # noqa: E402

DAY = 86_400


def _job(jobs: Path, name: str, *, ready_at: float | None = None, taken=False, result_at: float | None = None) -> Path:
    d = jobs / name
    d.mkdir()
    (d / "in").mkdir()
    (d / "code.py").write_text("print(1)")
    if ready_at is not None:
        (d / "ready").touch()
        os.utime(d / "ready", (ready_at, ready_at))
    if taken:
        (d / "taken").mkdir()
    if result_at is not None:
        (d / "result.json").write_text("{}")
        os.utime(d / "result.json", (result_at, result_at))
    return d


def test_waiting_jobs_are_claimed_oldest_first(tmp_path):
    now = time.time()
    _job(tmp_path, "c" * 32, ready_at=now - 1)
    _job(tmp_path, "a" * 32, ready_at=now - 3)
    _job(tmp_path, "b" * 32, ready_at=now - 2)
    _job(tmp_path, "d" * 32)                                     # the app is still writing it: no `ready` yet
    _job(tmp_path, "e" * 32, ready_at=now - 9, taken=True)       # another worker is running it
    _job(tmp_path, "f" * 32, ready_at=now - 9, taken=True, result_at=now)
    (tmp_path / ".heartbeat").write_text(str(now))
    assert [d.name[0] for d in runner._ready_jobs(tmp_path, set())] == ["a", "b", "c"]
    assert [d.name[0] for d in runner._ready_jobs(tmp_path)] == ["a", "b", "c"]      # without a memory, same answer


def test_an_idle_poll_does_not_look_inside_finished_jobs(tmp_path, monkeypatch):
    now = time.time()
    for i in range(300):
        _job(tmp_path, f"{i:032x}", ready_at=now - 100, taken=True, result_at=now - 50)
    settled: set[str] = set()
    assert runner._ready_jobs(tmp_path, settled) == []
    assert len(settled) == 300

    looked = []
    real_exists, real_stat = Path.exists, os.stat
    monkeypatch.setattr(Path, "exists", lambda self, *a, **k: looked.append(self) or real_exists(self, *a, **k))
    monkeypatch.setattr(os, "stat", lambda p, *a, **k: looked.append(p) or real_stat(p, *a, **k))
    assert runner._ready_jobs(tmp_path, settled) == []
    assert looked == []                                          # one directory listing, no per-folder checks

    new = _job(tmp_path, "f" * 32, ready_at=now)                 # a new job is still found straight away
    assert runner._ready_jobs(tmp_path, settled) == [new]


def test_a_job_becomes_claimable_once_ready_appears(tmp_path):
    settled: set[str] = set()
    d = _job(tmp_path, "a" * 32)
    assert runner._ready_jobs(tmp_path, settled) == []
    (d / "ready").touch()
    assert runner._ready_jobs(tmp_path, settled) == [d]


def test_the_memory_forgets_folders_that_were_removed(tmp_path):
    import shutil
    settled: set[str] = set()
    d = _job(tmp_path, "a" * 32, ready_at=time.time(), taken=True, result_at=time.time())
    runner._ready_jobs(tmp_path, settled)
    assert settled == {d.name}
    shutil.rmtree(d)
    runner._ready_jobs(tmp_path, settled)
    assert settled == set()


def test_old_finished_jobs_are_removed_and_recent_or_running_ones_kept(tmp_path):
    now = time.time()
    old_done = _job(tmp_path, "a" * 32, ready_at=now - 9 * DAY, taken=True, result_at=now - 8 * DAY)
    recent_done = _job(tmp_path, "b" * 32, ready_at=now - 9 * DAY, taken=True, result_at=now - 1 * DAY)   # file still fetchable
    running = _job(tmp_path, "c" * 32, ready_at=now - 30, taken=True)
    waiting = _job(tmp_path, "d" * 32, ready_at=now - 5)
    abandoned = _job(tmp_path, "e" * 32)                         # never got `ready` (the app crashed while writing it)
    os.utime(abandoned, (now - 8 * DAY, now - 8 * DAY))
    (tmp_path / ".heartbeat").write_text(str(now))
    os.utime(tmp_path / ".heartbeat", (now - 9 * DAY, now - 9 * DAY))

    assert runner.remove_old_jobs(tmp_path, keep_s=7 * DAY, now=now) == 2
    assert not old_done.exists() and not abandoned.exists()
    assert recent_done.exists() and running.exists() and waiting.exists()
    assert (tmp_path / ".heartbeat").exists()
    assert [d.name for d in runner._ready_jobs(tmp_path, set())] == [waiting.name]


async def test_the_runner_still_answers_jobs_with_many_old_folders(tmp_path):
    """End to end with the real runner process: 200 finished folders sit in /jobs, new jobs still run and come back in order."""
    import asyncio
    import subprocess

    from src.box.sandbox import Sandbox

    now = time.time()
    for i in range(200):
        _job(tmp_path, f"{i:032x}", ready_at=now - 100, taken=True, result_at=now - 50)
    env = {**os.environ, "SANDBOX_JOBS": str(tmp_path), "SANDBOX_WORKERS": "2"}
    proc = subprocess.Popen([sys.executable, str(Path(runner.__file__))], env=env)
    try:
        sb = Sandbox(str(tmp_path), mode="container")
        results = await asyncio.gather(*(sb.run(f"print({k})", {}, timeout_s=30) for k in range(4)))
    finally:
        proc.terminate()
        proc.wait(10)
    assert [r.get("stdout", "").strip() for r in results] == ["0", "1", "2", "3"], results
