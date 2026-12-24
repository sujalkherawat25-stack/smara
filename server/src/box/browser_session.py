"""In-app manager of per-session browser workers (see session_worker.py).

A worker is a separate process: Playwright needs a different event loop than
psycopg on Windows, and a crashed or hijacked page cannot touch the app.
Workers are capped, time out per step, and are closed when idle or when the
agent session ends. If a worker is gone when an approved click arrives, the
step fails safely and the agent must navigate again (and ask again).
"""
import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger(__name__)
PERSON_ACTIONS = ("person_view", "person_shot", "person_tap", "person_type", "person_key", "person_scroll")


# What the browser worker is told of this server's settings: how to start, and nothing else. The app's own environment holds the
# database password and the model, WhatsApp and Telegram keys; a page that breaks out of Chromium must not find them there.
WORKER_ENV = ("PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "DISPLAY", "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONUTF8", "PYTHONDONTWRITEBYTECODE",
              "VIRTUAL_ENV", "PLAYWRIGHT_BROWSERS_PATH", "BROWSER_PROFILE_ROOT", "BROWSER_CDP_URL",
              # Windows (development and tests)
              "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "PROGRAMFILES",
              "PROGRAMDATA")
WORKER_USER = "smarabrowser"          # made in the Dockerfile; owns nothing but its own home


def worker_user() -> tuple[int, int, str] | None:
    """(user, group, home) the browser runs as when the app itself is root, as in its container; None on a developer's PC.
    Another user cannot read the app's environment (/proc), the vault key file or people's kept files."""
    if os.name != "posix" or os.getuid() != 0:
        return None
    import pwd
    try:
        who = pwd.getpwnam(WORKER_USER)
    except KeyError:
        log.warning("no %s user in this image: the browser runs as the app's own user", WORKER_USER)
        return None
    return who.pw_uid, who.pw_gid, who.pw_dir


def keep_private(*folders: str) -> None:
    """Close people's folders to every user but the app's own, so the browser's user cannot look inside them."""
    if os.name != "posix" or os.getuid() != 0:
        return
    for folder in filter(None, folders):
        Path(folder).mkdir(parents=True, exist_ok=True)
        os.chmod(folder, 0o700)


def worker_settings() -> dict:
    """The Popen settings that keep the browser apart from the app: a bare environment and, on the server, its own user."""
    env = {k: v for k, v in os.environ.items() if k.upper() in WORKER_ENV}
    who = worker_user()
    if who is None:
        if os.environ.get("HOME"):
            env["HOME"] = os.environ["HOME"]
        return {"env": env}
    uid, gid, home = who
    env.pop("BROWSER_PROFILE_ROOT", None)     # the plain profile folders of before the vault are the app's; saved sign-ins come by pipe
    return {"env": {**env, "HOME": home, "USER": WORKER_USER, "LOGNAME": WORKER_USER}, "user": uid, "group": gid, "extra_groups": []}


def _host(url) -> str:
    """The site of an address ('www.' and 'm.' dropped), or '' when there is none."""
    import re
    return re.sub(r"^(?:www\.|m\.)", "", (re.sub(r"^[a-z]+://", "", str(url or "").lower()).split("/")[0].split("?")[0].split(":")[0]))


class BrowserSessions:
    # How many browsers run at once on this server (each a Chromium on its own virtual screen, about 300-500 MB). It was 3 for the
    # whole server, and every web search opens one of its own, so two chats browsing at once could be told "too many browser
    # sessions". BROWSER_MAX_SESSIONS sets it per server.
    DEFAULT_MAX = 6
    SLOT_WAIT_S = 30          # a chat that finds every browser busy waits this long for one before it is told to try again
    SLOW_SITE_S = 600         # a site whose step timed out is not tried again in this chat for this long
    SPARE_AFTER_S = 120       # a browser untouched this long is closed to make room for a chat that is waiting
    # One step's limit. Opening a slow page can take 30 s + a 25 s second try + 20 s + settling: a 45 s limit cut such steps off
    # and closed the browser, and the chat's next steps then failed with "no open page" (4 + 3 times in 10 days, Dec 2026).
    STEP_TIMEOUT_S = 100

    def __init__(self, max_sessions: int | None = None, idle_s: int = 600, step_timeout_s: int | None = None,
                 start_timeout_s: int = 60, slot_wait_s: float | None = None, spare_after_s: float | None = None,
                 store=None):
        if max_sessions is None:
            try:
                max_sessions = max(1, int(os.environ.get("BROWSER_MAX_SESSIONS") or self.DEFAULT_MAX))
            except ValueError:
                max_sessions = self.DEFAULT_MAX
        step_timeout_s = self.STEP_TIMEOUT_S if step_timeout_s is None else step_timeout_s
        self.slot_wait_s = self.SLOT_WAIT_S if slot_wait_s is None else slot_wait_s
        self.spare_after_s = self.SPARE_AFTER_S if spare_after_s is None else spare_after_s
        self._last: dict[str, str] = {}          # the last address each chat's browser showed, kept after the browser closes
        self._procs: dict[str, tuple[subprocess.Popen, float]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._pages: dict[str, dict] = {}       # last url/title seen per session, shown on approval cards
        self.max_sessions, self.idle_s, self.step_timeout_s = max_sessions, idle_s, step_timeout_s
        self.start_timeout_s = start_timeout_s
        self._starting = 0                       # workers being started now: they count against the cap too
        self._slow: dict[tuple[str, str], float] = {}     # (chat, site) -> when a step on that site last timed out
        # Saved sign-ins (saved_sites.SavedSites): each browser starts from the person's saved state and saves back on close.
        self.store = store
        self._meta: dict[str, tuple[str, float]] = {}     # chat -> (person, when its browser started), for saving back
        self._held: dict[str, float] = {}                 # chat -> until when: the person has a sign-in link open on it

    def page(self, sid: str) -> dict:
        return self._pages.get(sid, {})

    def alive(self, sid: str) -> bool:
        entry = self._procs.get(sid)
        return bool(entry) and entry[0].poll() is None

    def _start(self, tenant_id: str | None = None, state: dict | None = None) -> subprocess.Popen:
        extra = ["--tenant", str(tenant_id)] if tenant_id else []
        extra += ["--state"] if state is not None else []
        # Its own process group, so closing it also ends what it started (the virtual screen, Chromium and its crash reporter).
        # Killing only the worker left those running under the app, one virtual screen per closed browser.
        proc = subprocess.Popen([sys.executable, "-m", "src.box.session_worker", *extra], cwd=ROOT, text=True, bufsize=1,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                start_new_session=os.name == "posix", **worker_settings())
        if state is not None:                      # the first line: the person's saved sign-ins (decrypted only in memory)
            proc.stdin.write(json.dumps({"cookies": state.get("cookies", []), "origins": state.get("origins", []),
                                         "sites": list(state.get("sites", {}))}) + "\n")
            proc.stdin.flush()
        ready: list[str] = []
        reader = __import__("threading").Thread(target=lambda: ready.append(proc.stdout.readline()), daemon=True)
        reader.start()
        reader.join(self.start_timeout_s)          # a worker that never says it is ready must not hold the chat forever
        if not ready or not json.loads(ready[0] or "{}").get("ready"):
            stop_worker(proc)
            raise RuntimeError("browser worker failed to start")
        return proc

    def _exchange(self, proc: subprocess.Popen, cmd: dict) -> dict:
        proc.stdin.write(json.dumps(cmd) + "\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline() or '{"error": "browser worker exited"}')

    async def step(self, sid: str, args: dict, tenant_id: str | None = None, by_person: bool = False,
                   leave: str = "ask", search: bool = False) -> dict:
        """`leave`: what the step may send without the owner's tap, `search`: the words typed are a search (policy.step_leave)."""
        await self._reap()
        if str(args.get("action", "")).startswith("person_") and not by_person:
            return {"error": "unknown action"}
        if self._is_held(sid) and not by_person and args.get("action") not in ("saved_state",):   # a link left unused ends
            return {"error": "The person is signing in on this browser now, through the sign-in link Smara sent them. Do not use "
                             "the browser: stop and wait. You will get a message when they are done."}
        lock = self._locks.setdefault(sid, asyncio.Lock())
        async with lock:
            host = _host(args.get("url")) if args.get("action") == "navigate" else ""
            if host and time.monotonic() - self._slow.get((sid, host), -1e9) < self.SLOW_SITE_S:
                # A site that just took the whole step limit will do it again: 10 Dec 2026, one site timed out six times, 100 s each.
                return {"error": f"{host} did not answer a moment ago (the step ran out of time). Do not try it again: read the same thing "
                                 "from another site, or answer with what you already have and say it could not be reached."}
            if not self.alive(sid):
                if by_person:
                    return {"error": "This browser has closed. Ask Smara again in the chat."}
                if args.get("action") != "navigate":
                    return {"error": self.closed_note(sid)}
                if not await self._make_room(sid):
                    return {"error": f"all {self.max_sessions} of Smara's browsers are busy with other chats right now; try "
                                     "again in a minute"}
                self._starting += 1
                try:
                    state = await self._load(tenant_id)
                    start_args = (tenant_id,) if state is None else (tenant_id, state)
                    self._procs[sid] = (await asyncio.to_thread(self._start, *start_args), time.monotonic())
                    if tenant_id:
                        self._meta[sid] = (str(tenant_id), time.time())
                finally:
                    self._starting -= 1
            proc = self._procs[sid][0]
            cmd = {k: args[k] for k in ("action", "url", "ref", "text", "selector", "value", "links", "x", "y", "dy", "phone", "site")
                   if args.get(k) is not None}
            cmd.update(leave=leave, search=search)            # never from the model's arguments
            try:
                out = await asyncio.wait_for(asyncio.to_thread(self._exchange, proc, cmd), self.step_timeout_s)
            except asyncio.TimeoutError:
                where = host or _host(self._last.get(sid))
                if where:
                    self._slow[(sid, where)] = time.monotonic()
                    if len(self._slow) > 500:
                        self._slow.pop(next(iter(self._slow)))
                await self.close(sid, save=False)
                return {"error": f"browser step timed out after {self.step_timeout_s}s, so this browser was closed. "
                                 + self.closed_note(sid, only_where=True)}
            self._procs[sid] = (proc, time.monotonic())
            if isinstance(out, dict) and out.get("url"):
                self._last[sid] = str(out["url"])
                if len(self._last) > 1000:                    # a chat's last address is a convenience: forget the oldest
                    self._last.pop(next(iter(self._last)))
                self._pages[sid] = {"url": out["url"], "title": out.get("title", ""),
                                      "page": out.get("page") or self._pages.get(sid, {}).get("page", "")}
            return out

    def closed_note(self, sid: str, only_where: bool = False) -> str:
        """What to say when a chat's browser is gone (idle, timed out, or closed to make room): where it was, so the agent can
        open that page again and carry on instead of starting over."""
        url = self._last.get(sid)
        if not url or url.startswith(("about:", "chrome-error:")):
            return "Navigate to a page first." if only_where else "no open page: navigate first"
        head = "" if only_where else "this chat's browser was closed (unused for a while, or to make room for another chat). "
        return head + f"It was on {url}: navigate there again to carry on (anything typed into that page is gone)."

    async def _make_room(self, sid: str) -> bool:
        """A free browser for this chat: close the one unused longest if it has been idle a while, else wait for one."""
        deadline = time.monotonic() + self.slot_wait_s
        while len(self._procs) + self._starting >= self.max_sessions:
            now = time.monotonic()
            spare = [(last, other) for other, (_, last) in self._procs.items()
                     if other != sid and now - last > self.spare_after_s and not self._is_held(other)
                     and not (self._locks.get(other) and self._locks[other].locked())]
            if spare:
                await self.close(min(spare)[1])
                continue
            if now >= deadline:
                return False
            await asyncio.sleep(0.5)
            await self._reap()
        return True

    async def _reap(self) -> None:
        now = time.monotonic()
        for sid, (proc, last) in list(self._procs.items()):
            if proc.poll() is not None or (now - last > self.idle_s and not self._is_held(sid)):
                await self.close(sid, save=proc.poll() is None)

    async def close(self, sid: str, save: bool = True) -> None:
        entry = self._procs.get(sid)
        if entry and save and entry[0].poll() is None:
            await self._save(sid, entry[0])
        self._procs.pop(sid, None)
        self._pages.pop(sid, None)
        self._locks.pop(sid, None)
        self._meta.pop(sid, None)
        self._held.pop(sid, None)
        if entry:
            await asyncio.to_thread(stop_worker, entry[0])

    # ------------------------------------------------------------ saved sign-ins and the sign-in link

    def _is_held(self, sid: str) -> bool:
        until = self._held.get(sid)
        if until is not None and time.monotonic() > until:
            self._held.pop(sid, None)
            return False
        return until is not None

    def hold(self, sid: str, seconds: float) -> None:
        """The person has a sign-in link for this chat's browser: keep it open, and keep the agent off it, until then."""
        self._held[sid] = time.monotonic() + seconds

    def release(self, sid: str) -> None:
        self._held.pop(sid, None)

    def tenant_of(self, sid: str) -> str | None:
        return (self._meta.get(sid) or (None,))[0]

    async def _load(self, tenant_id) -> dict | None:
        if not (self.store and tenant_id):
            return None
        try:
            return await self.store.load(str(tenant_id))
        except Exception as e:                       # no vault key, or the database is down: a fresh browser, nothing saved
            log.warning("saved sign-ins could not be loaded: %s", type(e).__name__)
            return {}

    async def _save(self, sid: str, proc: subprocess.Popen, signed_in: str = "") -> bool:
        meta = self._meta.get(sid)
        if not (self.store and meta):
            return False
        try:
            out = await asyncio.wait_for(asyncio.to_thread(self._exchange, proc, {"action": "saved_state"}), 15)
            if not isinstance(out, dict) or not isinstance(out.get("state"), dict):
                return False
            await self.store.save(meta[0], out["state"], meta[1], signed_in=signed_in)
            return True
        except Exception as e:
            log.warning("browser state was not saved: %s", type(e).__name__)
            return False

    async def save_now(self, sid: str, signed_in: str = "") -> bool:
        """Save this chat's browser state now (the person just signed in to `signed_in`)."""
        entry = self._procs.get(sid)
        if not entry or entry[0].poll() is not None:
            return False
        async with self._locks.setdefault(sid, asyncio.Lock()):
            return await self._save(sid, entry[0], signed_in=signed_in)

    async def forget(self, tenant_id: str, sites: list[str]) -> None:
        """Signed out: drop those sites' cookies from every open browser of this person at once."""
        for sid, (person, _) in list(self._meta.items()):
            if person != str(tenant_id) or not self.alive(sid):
                continue
            for site in sites:
                async with self._locks.setdefault(sid, asyncio.Lock()):
                    try:
                        await asyncio.wait_for(asyncio.to_thread(self._exchange, self._procs[sid][0],
                                                                 {"action": "forget_site", "site": site}), 15)
                    except Exception:
                        await self.close(sid, save=False)       # could not clear it: close that browser instead
                        break

    async def erase(self, tenant_id: str) -> None:
        """This account is being deleted: close its browsers without saving anything, and remove its old plain profile folder."""
        for sid, (person, _) in list(self._meta.items()):
            if person == str(tenant_id):
                await self.close(sid, save=False)
                self._last.pop(sid, None)
        await asyncio.to_thread(erase_profile, str(tenant_id))

    async def close_all(self) -> None:
        for sid in list(self._procs):
            await self.close(sid)


def erase_profile(tenant_id: str) -> bool:
    """Delete the browser profile folder this account had before saved sign-ins moved to the vault. True when there was one."""
    import re
    import shutil
    base = os.environ.get("BROWSER_PROFILE_ROOT", "").strip()
    if not base or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tenant_id):
        return False
    folder = Path(base) / tenant_id
    if folder.is_symlink() or not folder.is_dir():
        return False
    shutil.rmtree(folder)
    return True


def stop_worker(proc: subprocess.Popen, grace_s: float = 3.0) -> None:
    """End a browser worker and everything it started, and collect its exit so no dead process is left behind. Asked to stop
    first (Chromium closes its profile cleanly), then killed if it is still there after `grace_s`."""
    group = os.name == "posix" and hasattr(os, "killpg")
    for sig, wait in ((signal.SIGTERM, grace_s), (getattr(signal, "SIGKILL", signal.SIGTERM), 2.0)):
        try:
            if group:
                os.killpg(proc.pid, sig)          # the worker leads its own group (start_new_session)
            elif proc.poll() is None:
                proc.kill() if sig != signal.SIGTERM else proc.terminate()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.wait(timeout=wait)
            if not group:
                return
            break
        except subprocess.TimeoutExpired:
            continue
    if group:                                     # the worker is gone; anything left in its group goes too
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
