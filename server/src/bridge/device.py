"""Browser on the owner's own device.

The owner's PC runs the Smara Browser Bridge, which connects OUT to this server (nothing on the PC is exposed),
long-polls for browser commands for its shop, runs them in the owner's own Brave/Chrome and posts the result.
Because the browser is the owner's, requests leave from their home IP and logins stay on their machine.

Security:
- pairing needs a one-time code the owner asks for in their authenticated chat (one hour, single use);
- the device token is random, shown once, and stored only as a hash; the owner can revoke it from chat;
- commands are the same small set the server browser accepts, and the same policy gates them (reads free,
  clicks and typing need approval or an owner-granted site) before a job is ever created here.
"""
import asyncio
import hashlib
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

PAIR_TTL = timedelta(hours=1)
ONLINE_WITHIN = timedelta(seconds=45)       # the bridge long-polls every ~25 s, so a live one is seen well inside this
JOB_TIMEOUT_S = 100           # a slow page takes up to ~90 s in the engine (two tries + settling); 60 s called a working PC "stalled"
CLAIM_WAIT_S = 15            # a PC that has not even picked a step up by now is busy or starting up (Brave cold start, waking from sleep)
STALL_COOLDOWN_S = 90        # after that, other steps fail at once instead of each waiting a full minute (seen 17 Nov: 3 minutes of silence)
POLL_S = 25
_stalled: dict[str, float] = {}
STALL_NOTE = ("The owner's PC browser did not respond (it is busy or still starting up). Do not retry it for about a minute: "
              "tell the owner in one short line, then either try again later or answer from what you already know.")


def mark_stalled(tenant_id: str) -> None:
    _stalled[str(tenant_id)] = time.monotonic()


def is_stalled(tenant_id: str) -> bool:
    return time.monotonic() - _stalled.get(str(tenant_id), float("-inf")) < STALL_COOLDOWN_S
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


async def start_pairing(pool, tenant_id: str) -> str:
    code = new_code()
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM bridge_pairings WHERE tenant_id = %s OR expires_at < now()", (tenant_id,))
        await conn.execute("INSERT INTO bridge_pairings (code_hash, tenant_id, expires_at) VALUES (%s, %s, %s)",
                           (_hash(code), tenant_id, datetime.now(timezone.utc) + PAIR_TTL))
    return code


async def complete_pairing(pool, code: str, device_name: str) -> dict | None:
    """Exchange a valid one-time code for a device token (returned once)."""
    token = secrets.token_urlsafe(32)
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "DELETE FROM bridge_pairings WHERE code_hash = %s AND expires_at > now() RETURNING tenant_id",
            (_hash(code.strip().upper()),))).fetchone()
        if row is None:
            return None
        await conn.execute("INSERT INTO bridge_devices (tenant_id, name, token_hash, last_seen_at) VALUES (%s, %s, %s, now())",
                           (row["tenant_id"], device_name[:60] or "PC", _hash(token)))
        t = await (await conn.execute("SELECT name FROM tenants WHERE id = %s", (row["tenant_id"],))).fetchone()
    return {"token": token, "shop": t["name"]}


async def device_for_token(pool, token: str) -> dict | None:
    async with pool.connection() as conn:
        return await (await conn.execute(
            """UPDATE bridge_devices SET last_seen_at = now() WHERE token_hash = %s AND revoked_at IS NULL
               RETURNING id, tenant_id, name""", (_hash(token),))).fetchone()


async def revoke_all(pool, tenant_id: str) -> int:
    async with pool.connection() as conn:
        cur = await conn.execute("UPDATE bridge_devices SET revoked_at = now() WHERE tenant_id = %s AND revoked_at IS NULL",
                                 (tenant_id,))
        await conn.execute("UPDATE bridge_jobs SET status = 'EXPIRED' WHERE tenant_id = %s AND status IN ('PENDING','CLAIMED')",
                           (tenant_id,))
        return cur.rowcount


async def online_device(pool, tenant_id: str) -> dict | None:
    async with pool.connection() as conn:
        return await (await conn.execute(
            """SELECT id, name FROM bridge_devices WHERE tenant_id = %s AND revoked_at IS NULL AND last_seen_at > %s
                ORDER BY last_seen_at DESC LIMIT 1""", (tenant_id, datetime.now(timezone.utc) - ONLINE_WITHIN))).fetchone()


REACHABLE_WITHIN = timedelta(minutes=10)    # a PC seen this recently is on and will pick the next step up on its next poll


async def reachable_device(pool, tenant_id: str) -> dict | None:
    """The shop's PC when it is, for browsing purposes, there: seen in the last few minutes. The helper only checks in
    between steps, so a slow page must not make the PC look gone and push the chat onto the server browser."""
    dev = await paired_device(pool, tenant_id)
    seen = dev.get("last_seen_at") if dev else None
    if seen and seen > datetime.now(timezone.utc) - REACHABLE_WITHIN:
        return dev
    return None


async def paired_device(pool, tenant_id: str) -> dict | None:
    """The shop's most recent PC that is paired (not revoked), online or not."""
    async with pool.connection() as conn:
        return await (await conn.execute(
            """SELECT id, name, last_seen_at FROM bridge_devices WHERE tenant_id = %s AND revoked_at IS NULL
                ORDER BY last_seen_at DESC NULLS LAST LIMIT 1""", (tenant_id,))).fetchone()


def offline_note(dev: dict | None) -> str:
    """What to tell the agent when the shop's PC is paired but its helper is not running right now."""
    if not dev:
        return ""
    from src import clock
    seen = dev["last_seen_at"].astimezone(clock.IST).strftime("%d %b %H:%M") if dev.get("last_seen_at") else "never"
    return (f"The owner's PC ({dev['name']}) is already paired, but it is not connected right now (last seen {seen} IST). "
            "Do NOT ask the owner to pair again or to run commands: tell them their PC just needs to be on (the helper starts "
            "by itself with Windows and with Smara Desktop), and offer to retry in a few minutes with schedule_followup.")


def cloud_note(dev: dict) -> str:
    """Added to a page opened in Smara's cloud browser because the owner's paired PC is off."""
    return (f"The owner's PC ({dev['name']}) is off or not answering, so this page opened in Smara's cloud browser. Sites the owner "
            "is signed in to on their PC are not signed in here. If a page needs their login or the site blocks this browser, "
            "say so plainly and offer to try again when their PC is on (schedule_followup). Do not ask them to pair again.")


async def claim_job(pool, device: dict) -> dict | None:
    async with pool.connection() as conn:
        row = await (await conn.execute(
            """UPDATE bridge_jobs SET status = 'CLAIMED', device_id = %(d)s, claimed_at = now()
                WHERE id = (SELECT id FROM bridge_jobs WHERE tenant_id = %(t)s AND status = 'PENDING'
                             AND created_at > now() - interval '2 minutes' ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id, command""", {"d": device["id"], "t": device["tenant_id"]})).fetchone()
    return {"job_id": str(row["id"]), "command": row["command"]} if row else None


async def finish_job(pool, device: dict, job_id: str, result: dict) -> bool:
    try:
        async with pool.connection() as conn:
            row = await (await conn.execute(
                """UPDATE bridge_jobs SET status = 'DONE', result = %s, done_at = now()
                    WHERE id::text = %s AND tenant_id = %s AND status = 'CLAIMED' RETURNING id""",
                (json.dumps(result, default=str)[:200_000], job_id, device["tenant_id"]))).fetchone()
    except Exception:
        return False
    if row is not None:
        _stalled.pop(str(device["tenant_id"]), None)       # it answered: it is not stalled any more
    return row is not None


async def run_pc_tool(pool, tenant_id: str, sid: str, tool: str, args: dict, timeout_s: int = 40) -> dict:
    """One call to a tool on the owner's paired PC (a job whose command names the tool), answered when the helper replies.
    The same queue the browser uses, so every PC capability reaches the PC the same way, and only the paired one."""
    paired = await paired_device(pool, tenant_id)
    if not paired:
        return {"error": "no PC is paired with this shop, so there is no PC folder to reach"}
    if not await reachable_device(pool, tenant_id):
        return {"error": offline_note(paired)}
    if is_stalled(tenant_id):
        return {"error": STALL_NOTE}
    cmd = {"tool": tool, **{k: v for k, v in args.items() if v is not None}}
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "INSERT INTO bridge_jobs (tenant_id, session_id, command) VALUES (%s, %s, %s) RETURNING id",
            (tenant_id, sid, json.dumps(cmd)))).fetchone()
    job_id, deadline = row["id"], time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        async with pool.connection() as conn:
            job = await (await conn.execute("SELECT status, result FROM bridge_jobs WHERE id = %s", (job_id,))).fetchone()
        if job["status"] == "DONE":
            return job["result"] or {}
        if job["status"] == "EXPIRED":
            return {"error": "the PC was disconnected"}
        await asyncio.sleep(0.4)
    async with pool.connection() as conn:
        await conn.execute("UPDATE bridge_jobs SET status = 'EXPIRED' WHERE id = %s AND status IN ('PENDING','CLAIMED')", (job_id,))
    mark_stalled(tenant_id)
    return {"error": f"the owner's PC did not answer within {timeout_s}s"}


class DeviceBrowser:
    """Same interface as BrowserSessions, executed on the owner's device via the job queue."""

    def __init__(self, pool, step_timeout_s: int = JOB_TIMEOUT_S):
        self.pool, self.step_timeout_s = pool, step_timeout_s
        self._pages: dict[str, dict] = {}
        self._open: set[str] = set()

    def alive(self, sid: str) -> bool:
        return sid in self._open

    def page(self, sid: str) -> dict:
        return self._pages.get(sid, {})

    async def step(self, sid: str, args: dict, tenant_id: str | None = None) -> dict:
        if not tenant_id:
            return {"error": "no shop for this browser step"}
        if not await reachable_device(self.pool, tenant_id):
            self._open.discard(sid)
            return {"error": "the owner's PC is not connected right now: it needs to be on with Smara Desktop (or the helper) running"}
        if is_stalled(tenant_id):
            return {"error": STALL_NOTE}
        cmd = {k: args[k] for k in ("action", "url", "ref", "text", "selector", "value", "links") if args.get(k) is not None}
        if cmd.get("action") != "navigate" and sid not in self._open:
            return {"error": "no open page: navigate first"}
        async with self.pool.connection() as conn:
            row = await (await conn.execute(
                "INSERT INTO bridge_jobs (tenant_id, session_id, command) VALUES (%s, %s, %s) RETURNING id",
                (tenant_id, sid, json.dumps(cmd)))).fetchone()
        job_id, started = row["id"], time.monotonic()
        deadline = started + self.step_timeout_s
        while time.monotonic() < deadline:
            async with self.pool.connection() as conn:
                job = await (await conn.execute("SELECT status, result FROM bridge_jobs WHERE id = %s", (job_id,))).fetchone()
            if job["status"] == "PENDING" and time.monotonic() - started > CLAIM_WAIT_S:
                async with self.pool.connection() as conn:
                    await conn.execute("UPDATE bridge_jobs SET status = 'EXPIRED' WHERE id = %s AND status = 'PENDING'", (job_id,))
                mark_stalled(tenant_id)
                return {"error": STALL_NOTE}
            if job["status"] == "DONE":
                out = job["result"] or {}
                if cmd.get("action") == "navigate" and not out.get("error"):
                    self._open.add(sid)
                if out.get("url"):
                    self._pages[sid] = {"url": out["url"], "title": out.get("title", ""),
                                      "page": out.get("page") or self._pages.get(sid, {}).get("page", "")}
                return out
            if job["status"] == "EXPIRED":
                return {"error": "the browser bridge was disconnected"}
            await asyncio.sleep(0.4)
        async with self.pool.connection() as conn:
            await conn.execute("UPDATE bridge_jobs SET status = 'EXPIRED' WHERE id = %s AND status IN ('PENDING','CLAIMED')", (job_id,))
        mark_stalled(tenant_id)
        return {"error": f"the browser on the owner's PC did not answer within {self.step_timeout_s}s. {STALL_NOTE}"}

    async def close(self, sid: str) -> None:
        self._open.discard(sid)
        self._pages.pop(sid, None)

    async def close_all(self) -> None:
        self._open.clear()
        self._pages.clear()


class BrowserRouter:
    """Picks the browser for each agent session. Smara's cloud browser (on the server, or a hosted remote browser when
    BROWSER_CDP_URL is set) is used FIRST, for every new page. The owner's own PC browser is used only when the cloud
    cannot do the job and the PC is on and answering:
      - the agent asks for it (browser_step on_pc=true: the owner's own accounts, which are signed in only on their PC), or
      - the cloud page needs a sign-in, an OTP, a payment or a CAPTCHA, or the site blocks or refuses the cloud browser.
    Once a chat is on the PC it stays there (a sign-in carries on there) until the PC stops answering; then the next page
    goes back to the cloud. Every result from a paired shop says which browser it came from, so the agent never pretends."""

    PC_NEEDS = frozenset({"login", "otp", "payment", "captcha", "blocked", "login_or_payment"})
    # A site that turned the cloud browser away (a "checking your browser" page, a CAPTCHA, a refused connection) does the same
    # on the next try. In one real chat (5 Dec 2026) Indeed, Jooble and SimplyHired were opened again and again after they had
    # refused, each try a page load and a model step. For a while the chat is told at once instead. Never a way around the wall.
    WALLS = frozenset({"captcha", "blocked"})
    WALL_FOR_S = 1800
    WALL_PAGE = 1500     # characters: a CAPTCHA box on a page full of content (a form's reCAPTCHA) is not a wall; the page was read

    def __init__(self, pool, server_browser, device_browser: DeviceBrowser | None = None, pc_allowed=None):
        self.server, self.device = server_browser, device_browser or DeviceBrowser(pool)
        self.pool = pool
        self._route: dict[str, object] = {}
        self._pc_allowed = pc_allowed or (lambda tenant_id: True)   # shops not allowed a PC always use the server browser
        self._walls: dict[str, dict[str, tuple[float, str, int]]] = {}   # chat -> site -> (when, what it showed, how often)

    def _wall(self, sid: str, url) -> tuple[str, str] | None:
        """(site, what it showed) when this site turned the cloud browser away in this chat lately."""
        site = site_of(url)
        seen = self._walls.get(sid, {}).get(site)
        if not site or not seen or time.monotonic() - seen[0] > self.WALL_FOR_S or seen[2] < self._needed(seen[1]):
            return None
        return site, seen[1]

    @staticmethod
    def _needed(what: str) -> int:
        """A refused connection can be a passing network fault: it counts as a wall the second time. A refusal page, the first."""
        return 2 if what == "refused the connection" else 1

    def _note_wall(self, sid: str, args: dict, out) -> None:
        if not isinstance(out, dict):
            return
        what = sorted(self.WALLS & set(out.get("needs_owner") or []))
        if what == ["captcha"] and len(str(out.get("text") or "")) >= self.WALL_PAGE:
            what = []
        what = what or (["refused the connection"] if out.get("refused") else [])
        site = site_of(args.get("url") if args.get("action") == "navigate" else out.get("url"))
        if not (what and site):
            return
        now, label = time.monotonic(), ", ".join(what)
        walls = self._walls.setdefault(sid, {})
        before = walls.get(site)
        seen = before[2] if before and before[1] == label and now - before[0] <= self.WALL_FOR_S else 0
        walls[site] = (now, label, seen + 1)
        for chat in list(self._walls):                       # forget what has expired, in every chat, so this never grows
            kept = {k: v for k, v in self._walls[chat].items() if now - v[0] <= self.WALL_FOR_S}
            if kept:
                self._walls[chat] = kept
            else:
                self._walls.pop(chat)

    async def _paired(self, tenant_id: str | None):
        if not tenant_id or not self._pc_allowed(tenant_id):
            return None
        return await paired_device(self.pool, tenant_id)

    async def pc_ready(self, tenant_id: str | None) -> bool:
        """The owner's PC can take a page right now: allowed, paired, seen recently and not stalled."""
        if not tenant_id or is_stalled(tenant_id) or not await self._paired(tenant_id):
            return False
        return bool(await reachable_device(self.pool, tenant_id))

    def _backend(self, sid: str):
        return self._route.get(sid)

    def alive(self, sid: str) -> bool:
        b = self._backend(sid)
        return bool(b) and b.alive(sid)

    def page(self, sid: str) -> dict:
        b = self._backend(sid)
        return b.page(sid) if b else {}

    def where(self, sid: str) -> str:
        b = self._backend(sid)
        return "device" if b is self.device else ("server" if b else "")

    def _cloud_failed(self, out) -> bool:
        if not isinstance(out, dict):
            return False
        return bool(self.PC_NEEDS & set(out.get("needs_owner") or [])) or bool(out.get("error"))

    async def _on_pc(self, sid: str, args: dict, tenant_id: str, why: str) -> dict | None:
        """Open this page in the owner's PC browser. None when the PC did not take it (the caller stays in the cloud)."""
        out = await self.device.step(sid, args, tenant_id=tenant_id)
        if not isinstance(out, dict) or out.get("error"):
            await self.device.close(sid)
            return None
        old = self._route.get(sid)
        if old is not None and old is not self.device:
            await old.close(sid)
        self._route[sid] = self.device
        return {**out, "browser": "pc", "note": why}

    async def step(self, sid: str, args: dict, tenant_id: str | None = None) -> dict:
        args = dict(args)
        want_pc = bool(args.pop("on_pc", False))
        b = self._backend(sid)
        navigate = args.get("action") == "navigate"
        if b is self.device and navigate and not await self.pc_ready(tenant_id):
            await b.close(sid)                                   # the PC went away or stopped answering: back to the cloud
            self._route.pop(sid, None)
            b = None
        if b is self.device:
            out = await b.step(sid, args, tenant_id=tenant_id)
            if navigate and isinstance(out, dict) and out.get("error") and not await self.pc_ready(tenant_id):
                await b.close(sid)                               # it stalled on this page: open it in the cloud instead
                self._route.pop(sid, None)
                return await self._cloud(sid, args, tenant_id, pc_failed=True)
            return out
        if b is not None and not (navigate and want_pc):
            if navigate and b is self.server and self._wall(sid, args.get("url")):
                return await self._cloud(sid, args, tenant_id)
            out = await b.step(sid, args, tenant_id=tenant_id)
            if b is self.server:
                self._note_wall(sid, args, out)
            return out
        if not navigate:
            return {"error": "no open page: navigate first"}
        if want_pc and await self.pc_ready(tenant_id):
            got = await self._on_pc(sid, args, tenant_id, "Opened in the owner's own PC browser, as asked: their sign-ins are there.")
            if got is not None:
                return got
        return await self._cloud(sid, args, tenant_id, pc_failed=want_pc)

    async def _cloud(self, sid: str, args: dict, tenant_id: str | None, pc_failed: bool = False) -> dict:
        if wall := self._wall(sid, args.get("url")):
            site, what = wall
            if not pc_failed and await self.pc_ready(tenant_id):
                why = (f"{site} turned Smara's cloud browser away earlier in this chat ({what}), so it opened in the owner's own "
                       "PC browser instead.")
                if got := await self._on_pc(sid, args, tenant_id, why):
                    return got
            return {"error": f"{site} turned Smara's cloud browser away earlier in this chat ({what}), so it was not opened again: "
                             "it would show the same page. Use another site that has the same information. If only this site has "
                             "it, tell the owner plainly (it may open in their own browser).", "refused": True, "browser": "cloud"}
        self._route[sid] = self.server
        out = await self.server.step(sid, args, tenant_id=tenant_id)
        self._note_wall(sid, args, out)
        paired = await self._paired(tenant_id)
        if not paired or not isinstance(out, dict):
            return out
        if self._cloud_failed(out) and not pc_failed and await self.pc_ready(tenant_id):
            why = ("This page needed a sign-in or was blocked in Smara's cloud browser, so it opened in the owner's own PC "
                   "browser instead.")
            if got := await self._on_pc(sid, args, tenant_id, why):
                return got
        if await self.pc_ready(tenant_id):
            note = ("Opened in Smara's cloud browser (used first). The owner's sign-ins are not here: for their own accounts "
                    "navigate again with on_pc=true.")
        else:
            note = cloud_note(paired)
        return {**out, "browser": "cloud", "note": note}

    async def close(self, sid: str) -> None:
        b = self._route.pop(sid, None)
        if b:
            await b.close(sid)

    async def close_all(self) -> None:
        self._walls.clear()
        await self.server.close_all()
        await self.device.close_all()
        self._route.clear()


def site_of(url) -> str:
    """The site of an address, without www.: walls are remembered per site."""
    url = str(url or "")
    host = (urlparse(url if "//" in url else "https://" + url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host
