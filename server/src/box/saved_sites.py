"""The person's saved sign-ins for Smara's cloud browser, encrypted in the vault (one per person).

What is kept is what a browser keeps after a sign-in: cookies and site storage. Never a password: the person types that
themselves on the sign-in page (signin_link.py), and nothing they type is stored or shown to the agent.

  - Each new browser for the person starts from this state; when it closes, its cookies are saved back (cookie choices too).
  - A site the person signed in to through a sign-in link is listed with the day it was saved. After SITE_DAYS it is
    forgotten: its cookies are dropped the next time anything loads.
  - "sign out of <site>" drops that site's cookies here and in every open browser of the person at once.
  - Erasing the person's account destroys their vault key, so every copy (backups too) becomes unreadable.
"""
from __future__ import annotations

import json
import re
import time

from src import vault

SECRET = "browser_state"
SITE_DAYS = 30
MAX_BYTES = 3_000_000
SIGNED_OUT_KEEP_S = 2 * 86400


def site_of(url_or_site: str) -> str:
    """'https://www.swiggy.com/x' -> 'swiggy.com'. The last two labels, or three for .co.in-style names."""
    host = re.sub(r"^[a-z]+://", "", str(url_or_site or "").strip().lower()).split("/")[0].split("?")[0].split(":")[0]
    host = host.lstrip(".")
    parts = [p for p in host.split(".") if p]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _on(domain_or_origin: str, site: str) -> bool:
    host = re.sub(r"^[a-z]+://", "", str(domain_or_origin or "").lower()).split("/")[0].split(":")[0].lstrip(".")
    return host == site or host.endswith("." + site)


def empty() -> dict:
    return {"cookies": [], "origins": [], "sites": {}, "signed_out": {}}


def _drop(state: dict, site: str) -> None:
    state["cookies"] = [c for c in state.get("cookies", []) if not _on(c.get("domain", ""), site)]
    state["origins"] = [o for o in state.get("origins", []) if not _on(o.get("origin", ""), site)]


def tidy(state: dict, now: float | None = None) -> dict:
    """Sites saved more than SITE_DAYS ago are forgotten; expired cookies and old sign-out notes go."""
    now = time.time() if now is None else now
    for site, info in list(state.get("sites", {}).items()):
        if now - float(info.get("saved_at", 0)) > SITE_DAYS * 86400:
            _drop(state, site)
            state["sites"].pop(site, None)
    state["cookies"] = [c for c in state.get("cookies", []) if not (0 < float(c.get("expires", -1)) < now)]
    state["signed_out"] = {s: t for s, t in state.get("signed_out", {}).items() if now - float(t) < SIGNED_OUT_KEEP_S}
    return state


def merge(saved: dict, browser: dict, started_at: float, signed_in: str = "", now: float | None = None) -> dict:
    """What a closing browser had, laid over what was saved (the browser's cookies are newer). A site signed out of after
    that browser started is not brought back by it."""
    now = time.time() if now is None else now
    out = {**empty(), **saved}
    gone = {s for s, t in out.get("signed_out", {}).items() if float(t) >= started_at}
    key = lambda c: (c.get("name"), c.get("domain"), c.get("path"))
    cookies = {key(c): c for c in out.get("cookies", [])}
    for c in browser.get("cookies", []):
        if not any(_on(c.get("domain", ""), s) for s in gone):
            cookies[key(c)] = c
    out["cookies"] = list(cookies.values())
    origins = {o.get("origin"): o for o in out.get("origins", [])}
    for o in browser.get("origins", []):
        if not any(_on(o.get("origin", ""), s) for s in gone):
            origins[o.get("origin")] = o
    out["origins"] = list(origins.values())
    for s in list(out.get("sites", {})):       # used again and still signed in: its 30 days start again (sliding)
        if s not in gone and any(_on(c.get("domain", ""), s) for c in browser.get("cookies", [])):
            out["sites"][s] = {**out["sites"][s], "saved_at": now}
    if signed_in:
        out["sites"] = {**out.get("sites", {}), signed_in: {"saved_at": now}}
        out["signed_out"] = {s: t for s, t in out.get("signed_out", {}).items() if s != signed_in}
    return tidy(out, now)


def sign_out(state: dict, site: str = "", now: float | None = None) -> tuple[dict, list[str]]:
    """Drop one site (or every signed-in site when site is ''). Returns the state and the sites dropped."""
    now = time.time() if now is None else now
    sites = list(state.get("sites", {})) if not site else [site_of(site)]
    for s in sites:
        _drop(state, s)
        state.get("sites", {}).pop(s, None)
        state.setdefault("signed_out", {})[s] = now
    return state, sites


class SavedSites:
    """Load and save one person's browser state through the vault."""

    def __init__(self, pool):
        self.pool = pool

    async def load(self, tenant_id: str) -> dict:
        raw = await vault.get_secret(self.pool, tenant_id, SECRET)
        try:
            return tidy({**empty(), **json.loads(raw)}) if raw else empty()
        except ValueError:
            return empty()

    async def store(self, tenant_id: str, state: dict) -> None:
        data = json.dumps(tidy(state), separators=(",", ":"))
        if len(data) > MAX_BYTES:                 # a runaway site: keep the sign-ins, drop the rest of the cookies
            keep = set(state.get("sites", {}))
            state["cookies"] = [c for c in state["cookies"] if any(_on(c.get("domain", ""), s) for s in keep)]
            state["origins"] = [o for o in state["origins"] if any(_on(o.get("origin", ""), s) for s in keep)]
            data = json.dumps(state, separators=(",", ":"))[:MAX_BYTES * 2]
        await vault.put_secret(self.pool, tenant_id, SECRET, data)

    async def save(self, tenant_id: str, browser: dict, started_at: float, signed_in: str = "") -> None:
        await self.store(tenant_id, merge(await self.load(tenant_id), browser, started_at, signed_in))

    async def sites(self, tenant_id: str) -> dict:
        return (await self.load(tenant_id)).get("sites", {})

    async def sign_out(self, tenant_id: str, site: str = "") -> list[str]:
        state, gone = sign_out(await self.load(tenant_id), site)
        await self.store(tenant_id, state)
        return gone
