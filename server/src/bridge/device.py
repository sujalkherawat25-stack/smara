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
import hashlib
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

PAIR_TTL = timedelta(hours=1)
ONLINE_WITHIN = timedelta(seconds=45)       # the bridge long-polls every ~25 s, so a live one is seen well inside this
POLL_S = 25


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
    return row is not None


class BrowserRouter:
    """Smara's own cloud browser for every agent session, with one memory: a site that turned the browser away in a chat (a
    CAPTCHA, a block, a refused connection) is not opened again and again, and the chat is told at once. The owner's own PC
    is never used for browsing: work on their PC goes through run_on_pc, which Smara for Windows does with its own approvals."""

    WALLS = frozenset({"captcha", "blocked"})
    WALL_FOR_S = 1800
    WALL_PAGE = 1500     # characters: a CAPTCHA box on a page full of content (a form's reCAPTCHA) is not a wall; the page was read

    def __init__(self, pool, server_browser):
        self.pool, self.server = pool, server_browser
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

    def alive(self, sid: str) -> bool:
        return self.server.alive(sid)

    def page(self, sid: str) -> dict:
        return self.server.page(sid)

    async def step(self, sid: str, args: dict, tenant_id: str | None = None, leave: str = "ask", search: bool = False) -> dict:
        """`leave` and `search` come from the app (policy.browser_leave) and go to the browser unchanged: they decide what a click
        may send without the owner's tap. Named here, not taken as **kwargs, so a new one cannot be dropped without notice."""
        args = {k: v for k, v in args.items() if k != "on_pc"}     # an old habit from the PC browser: ignored here
        navigate = args.get("action") == "navigate"
        if not navigate and not self.server.alive(sid):
            return {"error": "no open page: navigate first"}
        if navigate and (wall := self._wall(sid, args.get("url"))):
            site, what = wall
            return {"error": f"{site} turned Smara's cloud browser away earlier in this chat ({what}), so it was not opened again: "
                             "it would show the same page. Use another site that has the same information. If only this site has "
                             "it, tell the owner plainly.", "refused": True, "browser": "cloud"}
        out = await self.server.step(sid, args, tenant_id=tenant_id, leave=leave, search=search)
        self._note_wall(sid, args, out)
        return {**out, "browser": "cloud"} if isinstance(out, dict) else out

    def cleared(self, sid: str, site: str) -> None:
        """The person got past that site's check themselves (sign-in link): the chat may open it again."""
        walls = self._walls.get(sid, {})
        for known in list(walls):
            if known == site or known.endswith("." + site):
                walls.pop(known, None)

    async def close(self, sid: str) -> None:
        await self.server.close(sid)

    async def erase(self, tenant_id: str) -> None:
        await self.server.erase(tenant_id)

    async def close_all(self) -> None:
        self._walls.clear()
        await self.server.close_all()


def site_of(url) -> str:
    """The site of an address, without www.: walls are remembered per site."""
    url = str(url or "")
    host = (urlparse(url if "//" in url else "https://" + url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host
