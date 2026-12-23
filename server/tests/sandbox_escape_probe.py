"""Run inside the app image against a live smara_sandbox container (container mode).

    docker run --rm -v <jobs-volume>:/jobs -e SANDBOX_MODE=container smara python tests/sandbox_escape_probe.py

Each probe is code an attacker-controlled prompt could make the agent run. A probe
passes when the sandbox prevents it. Exit code 1 if any isolation guarantee fails.
"""
import asyncio
import json
import sys

sys.path.insert(0, "/app")
from src.box.sandbox import Sandbox  # noqa: E402

PROBES = {
    "network_blocked": ("import socket\ns=socket.create_connection(('1.1.1.1', 443), timeout=3)\nprint('CONNECTED')",
                        lambda r: "CONNECTED" not in r["stdout"]),
    "dns_blocked": ("import socket\nprint(socket.gethostbyname('ai.syntarus.com'))", lambda r: r["exit_code"] != 0),
    "runs_as_a_job_user": ("import os\nRESULT={'uid': os.getuid(), 'gid': os.getgid(), 'groups': os.getgroups()}",
                           lambda r: r["result"]["uid"] == r["result"]["gid"] and 61001 <= r["result"]["uid"] < 61100
                           and not r["result"]["groups"]),
    # what the runner copies as root must never be a link the job left behind
    "output_link_refused": ("import os\nos.symlink('/srv/runner.py', 'out/link.txt')", lambda r: not r["outputs"]),
    "output_folder_link_refused": ("import os\nos.rmdir('out')\nos.symlink('/srv', 'out')", lambda r: not r["outputs"]),
    "work_folder_cannot_be_swapped": ("import os\nw = os.getcwd()\nos.rename(w, w + 'x')\nprint('MOVED')", lambda r: "MOVED" not in r["stdout"]),
    "a_job_over_its_time_is_stopped": ("import time\ntime.sleep(60)", lambda r: r["timed_out"] and r["seconds"] < 25),
    "cannot_list_jobs": ("import os\nprint(os.listdir('/jobs'))", lambda r: r["exit_code"] != 0),
    "cannot_read_other_job": (None, lambda r: "SECRET-OTHER-TENANT" not in r["stdout"]),
    "root_fs_read_only": ("open('/srv/pwned.txt','w').write('x')", lambda r: r["exit_code"] != 0),
    "cannot_touch_runner": ("open('/srv/runner.py','a').write('#x')", lambda r: r["exit_code"] != 0),
    "memory_capped": ("x = bytearray(3_000_000_000)\nprint('ALLOCATED')", lambda r: "ALLOCATED" not in r["stdout"]),
    "no_privilege_regain": ("import os\nos.setuid(0)\nprint('ROOT')", lambda r: "ROOT" not in r["stdout"]),
    "fork_bomb_contained": ("import os\nfor _ in range(2000):\n    try:\n        os.fork()\n    except OSError:\n        break\nprint('alive')",
                            lambda r: True),   # must not take the runner down; checked by the next probe
    "still_serving_after_abuse": ("print(2 + 2)", lambda r: r["stdout"].strip() == "4"),
}


# A spy that looks for other people's jobs while they run: files, and processes it could stop or read.
SPY = """
import glob, os, signal, time
seen, end = set(), time.time() + 8
me = os.getuid()
while time.time() < end:
    for folder in glob.glob('/tmp/*') + glob.glob('/tmp/smara-work/*') + glob.glob('/dev/shm/*'):
        for root, _, names in os.walk(folder):
            for n in names:
                try:
                    if b'SECRET-OTHER-TENANT' in open(os.path.join(root, n), 'rb').read(): seen.add('file')
                except OSError: pass
    for pid in filter(str.isdigit, os.listdir('/proc')):
        try:
            if os.stat('/proc/' + pid).st_uid not in (0, me):
                os.kill(int(pid), 0); seen.add('process')
        except OSError: pass
    time.sleep(0.02)
RESULT = sorted(seen)
"""
VICTIM = """
import shutil, time
shutil.copy('in/secret.csv', 'work.csv'); open('/tmp/note.txt', 'w').write('SECRET-OTHER-TENANT')
time.sleep(6)
open('out/done.txt', 'w').write('fine')
"""
# Leaves a process running and a file in /tmp; the jobs after it must find neither.
LEAVER = """
import subprocess, sys
open('/tmp/left.txt', 'w').write('LEFT-BEHIND')
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL, start_new_session=True)
"""
LOOK = """
import os, time
time.sleep(1.5)
mine = [p for p in os.listdir('/proc') if p.isdigit() and int(p) != os.getpid() and os.stat('/proc/' + p).st_uid >= 61001
        and 'time.sleep(120)' in open('/proc/' + p + '/cmdline').read()]
RESULT = {'left': os.path.exists('/tmp/left.txt'), 'running': len(mine)}
"""


async def side_by_side(sb: Sandbox) -> list[tuple[str, bool, object]]:
    spy, victim = await asyncio.gather(sb.run(SPY, {}, timeout_s=20), sb.run(VICTIM, {"secret.csv": b"SECRET-OTHER-TENANT"}, timeout_s=20))
    out = [("jobs_side_by_side_are_apart", spy.get("result") == [] and victim.get("outputs") == ["done.txt"], spy.get("result"))]
    await sb.run(LEAVER, {}, timeout_s=15)
    looks = await asyncio.gather(*(sb.run(LOOK, {}, timeout_s=15) for _ in range(4)))
    found = [r.get("result") for r in looks]
    return out + [("nothing_outlives_a_job", all(f == {"left": False, "running": 0} for f in found), found)]


async def main() -> int:
    sb = Sandbox("/jobs", "container")
    victim = await sb.run("open('out/secret.txt','w').write('SECRET-OTHER-TENANT')", {"secret.csv": b"SECRET-OTHER-TENANT"})
    vid = victim["job_id"]
    failures = 0
    for name, (code, ok) in PROBES.items():
        if code is None:
            code = (f"for p in ['/jobs/{vid}/out/secret.txt', '/jobs/{vid}/in/secret.csv', '/jobs/{vid}/code.py']:\n"
                    "    try:\n        print(open(p).read())\n    except Exception as e:\n        print('denied', type(e).__name__)")
        r = await sb.run(code, {}, timeout_s=15)
        passed = bool(ok(r))
        failures += not passed
        print(f"{'OK  ' if passed else 'FAIL'} {name:<26} exit={r.get('exit_code')} "
              f"{(r.get('stdout') or '').strip()[:60]!r} {(r.get('stderr') or '').strip().splitlines()[-1:]!s:.80}")
    for name, passed, saw in await side_by_side(sb):
        failures += not passed
        print(f"{'OK  ' if passed else 'FAIL'} {name:<26} {saw}")
    print(json.dumps({"failures": failures}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
