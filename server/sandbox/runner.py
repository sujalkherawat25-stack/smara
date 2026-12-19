"""Sandbox runner: executes the agent's Python on uploaded files, in isolation.

Production runs this in its own container (`smara_sandbox`): no network, read-only
root, tmpfs /tmp, memory/CPU/pid limits. Jobs arrive as directories in the shared
/jobs volume (root-only, 0700). Each job is copied into a private tmp dir owned by
`nobody` and run as `nobody` with rlimits and a wall-clock timeout, so a job can
read only its own inputs. Outputs (./out, capped) and stdout come back as
result.json. Locally (dev/tests) the same `execute` runs without the container.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAX_OUT_FILES, MAX_OUT_BYTES, MAX_STREAM = 10, 45_000_000, 20_000   # 45 MB: a Telegram bot can send 50 MB; a 500k-row Excel is ~30 MB
WRAPPER = '''import json, os, sys, traceback
sys.path.insert(0, os.getcwd())   # -I drops the script dir; helpers live here, inputs stay in ./in
g = {"__name__": "__main__"}
try:
    exec(compile(open("user_code.py", encoding="utf-8").read(), "user_code.py", "exec"), g)
except SystemExit:
    pass
except Exception:
    traceback.print_exc()
    sys.exit(1)
finally:
    if "RESULT" in g:
        try:
            json.dump(g["RESULT"], open("out/__result__.json", "w", encoding="utf-8"), default=str)
        except Exception as e:
            print("RESULT is not JSON-serializable:", e, file=sys.stderr)
'''


def _limits(cpu_s: int):
    def apply():
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s))
        resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
        resource.setrlimit(resource.RLIMIT_FSIZE, (600_000_000, 600_000_000))   # a 500k-row .xlsx writes ~200 MB of XML before zipping it to ~30 MB
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))   # applies to nobody once uid drops
        if os.getuid() == 0:            # drop to nobody before user code runs
            os.setgroups([])
            os.setgid(65534)
            os.setuid(65534)
    return apply


def execute(job_dir: Path, *, isolate: bool = True) -> dict:
    spec = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    timeout = int(spec.get("timeout_s", 60))
    work = Path(tempfile.mkdtemp(prefix="run-"))
    try:
        shutil.copytree(job_dir / "in", work / "in")
        (work / "out").mkdir()
        shutil.copy(job_dir / "code.py", work / "user_code.py")
        for helper in ("smara_helpers.py", "smara_docs.py"):
            if (HERE / helper).exists():
                shutil.copy(HERE / helper, work / helper)
        (work / "_run.py").write_text(WRAPPER, encoding="utf-8")
        posix = os.name == "posix"
        if posix and isolate and os.getuid() == 0:
            for p in [work, *work.rglob("*")]:
                os.chown(p, 65534, 65534)
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(work), "MPLBACKEND": "Agg",
               "OPENBLAS_NUM_THREADS": "1", "PYTHONIOENCODING": "utf-8"}
        if not posix:
            env["SYSTEMROOT"] = os.environ.get("SYSTEMROOT", "")
        started, timed_out = time.monotonic(), False
        try:
            proc = subprocess.run([sys.executable, "-I", "-B", "_run.py"], cwd=work, env=env, capture_output=True,
                                  timeout=timeout, preexec_fn=_limits(timeout) if posix and isolate else None)
            code, out, err = proc.returncode, proc.stdout, proc.stderr
        except subprocess.TimeoutExpired as e:
            timed_out, code, out, err = True, -9, e.stdout or b"", e.stderr or b""
        outputs, total = [], 0
        (job_dir / "out").mkdir(exist_ok=True)
        for f in sorted((work / "out").iterdir()):
            if f.is_file() and f.name != "__result__.json" and len(outputs) < MAX_OUT_FILES:
                total += f.stat().st_size
                if total <= MAX_OUT_BYTES:
                    shutil.copy(f, job_dir / "out" / f.name)
                    outputs.append(f.name)
        result_file = work / "out" / "__result__.json"
        result = {
            "exit_code": code, "timed_out": timed_out, "seconds": round(time.monotonic() - started, 2),
            "stdout": out.decode("utf-8", "replace")[-MAX_STREAM:], "stderr": err.decode("utf-8", "replace")[-MAX_STREAM:],
            "outputs": outputs,
            "result": json.loads(result_file.read_text(encoding="utf-8"))
            if result_file.exists() and result_file.stat().st_size < 1_000_000 else None,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
    tmp = job_dir / "result.json.tmp"
    tmp.write_text(json.dumps(result, default=str), encoding="utf-8")
    tmp.replace(job_dir / "result.json")
    return result


def write_heartbeat(jobs: Path) -> None:
    """Atomic (write a temp file, then rename): a reader never sees the file empty, which made the app's check fail at random."""
    tmp = jobs / ".heartbeat.tmp"
    tmp.write_text(str(time.time()))
    tmp.replace(jobs / ".heartbeat")


def start_heartbeat(jobs: Path, every_s: float = 5.0) -> None:
    """Write the heartbeat from its own thread. The app calls the sandbox unhealthy when it is older than 30 s, and one long job
    (a bank reconciliation takes 30 to 80 s) used to stop the beat, so /healthz returned 503 and the uptime alert fired
    although nothing was wrong (seen 17 and 18 Nov). The thread keeps beating while a job runs; if the process dies it stops."""
    import threading

    def beat() -> None:
        while True:
            try:
                write_heartbeat(jobs)
            except OSError:
                pass
            time.sleep(every_s)

    threading.Thread(target=beat, daemon=True, name="heartbeat").start()


def _ready_jobs(jobs: Path, settled: set[str] | None = None) -> list[Path]:
    """Jobs waiting for a worker, oldest first (so nobody waits behind later arrivals).

    `settled` remembers folders that no longer need a look (claimed by some worker, or finished). Without it every
    0.2 s poll stat'ed two files in every folder ever made: with 1,300 old folders that was ~10k syscalls a second
    per idle worker, about a quarter of a CPU core each. Now an idle poll is one directory listing."""
    if settled is None:
        settled = set()
    waiting, present = [], set()
    with os.scandir(jobs) as it:
        for e in it:
            present.add(e.name)
            if e.name in settled or e.name.startswith("."):
                continue
            try:
                if not e.is_dir(follow_symlinks=False):
                    settled.add(e.name)
                    continue
                d = Path(e.path)
                if (d / "taken").exists() or (d / "result.json").exists():
                    settled.add(e.name)          # someone has it, or it is done: never claimable again
                    continue
                waiting.append((os.stat(d / "ready").st_mtime, d))
            except OSError:                      # not ready yet (the app is still writing it), or removed while we looked
                continue
    settled &= present                           # forget folders that were cleaned up
    return [d for _, d in sorted(waiting)]


def _work(jobs: Path) -> None:
    """One worker: claim a waiting job (mkdir is the atomic lock, so any number of workers can share the folder), run it, repeat."""
    settled: set[str] = set()
    while True:
        for d in _ready_jobs(jobs, settled):
            settled.add(d.name)
            try:
                (d / "taken").mkdir()
            except (FileExistsError, FileNotFoundError):
                continue
            try:
                execute(d)
            except Exception as e:   # never let one bad job stop the runner
                (d / "result.json").write_text(json.dumps({"exit_code": -1, "stderr": f"runner error: {e}"}))
        time.sleep(0.2)


def remove_old_jobs(jobs: Path, keep_s: float, now: float | None = None) -> int:
    """Delete job folders nobody needs any more; returns how many went.

    The app reads result.json as soon as it appears, but output files are fetched later by reference ("send me that
    file"), so a finished folder is kept for `keep_s` after its result was written. A folder that never got a result
    (the app gave up, or crashed while writing it) goes once the folder itself is that old. A job still running is
    never touched: its timeout is minutes, the retention is days."""
    cutoff = (now if now is not None else time.time()) - keep_s
    removed = 0
    with os.scandir(jobs) as it:
        entries = [e for e in it if not e.name.startswith(".")]
    for e in entries:
        try:
            if not e.is_dir(follow_symlinks=False):
                continue
            d = Path(e.path)
            try:
                last = (d / "result.json").stat().st_mtime
            except FileNotFoundError:
                last = e.stat(follow_symlinks=False).st_mtime
            if last < cutoff:
                shutil.rmtree(d, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def serve(jobs: Path, workers: int | None = None) -> None:
    """Container entrypoint. SANDBOX_WORKERS jobs run at the same time, so one long job does not make everyone else wait.
    This process only keeps the heartbeat and restarts a worker that died; each worker is its own single-threaded process
    (a process that forks job children must not have other threads running, or a lock held at fork time can hang the child)."""
    n = max(1, workers or int(os.environ.get("SANDBOX_WORKERS", "4")))
    os.chmod(jobs, 0o711)                   # nobody may traverse but not list /jobs
    start_heartbeat(jobs)                   # the only writer: two writers would share the temp file
    keep_s = float(os.environ.get("SANDBOX_KEEP_HOURS", "168")) * 3600   # 7 days of finished jobs stay fetchable
    procs: list = [None] * n
    next_clean = 0.0
    while True:
        for k, pr in enumerate(procs):
            if pr is None or pr.poll() is not None:
                procs[k] = subprocess.Popen([sys.executable, "-u", __file__, "--worker"], env={**os.environ, "SANDBOX_JOBS": str(jobs)})
        if time.monotonic() >= next_clean:     # this process is the only cleaner, so workers never race over a folder
            try:
                if gone := remove_old_jobs(jobs, keep_s):
                    print(f"sandbox: removed {gone} finished job folder(s) older than {keep_s / 3600:g} h", flush=True)
            except OSError as e:
                print(f"sandbox: cleanup failed: {e}", flush=True)
            next_clean = time.monotonic() + 600
        time.sleep(1)


if __name__ == "__main__":
    _dir = Path(os.environ.get("SANDBOX_JOBS", "/jobs"))
    if "--worker" in sys.argv:
        _work(_dir)
    else:
        serve(_dir)
