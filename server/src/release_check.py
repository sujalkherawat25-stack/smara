"""After a release starts: does the new version really work end to end, beyond "the health page answers"?

    docker exec -w /app -e PYTHONPATH=/app smara_app python -m src.release_check

deploy/release.sh runs this right after the new container is healthy and rolls back to the previous image when it fails.
It changes nothing and messages no one: it reads pages over localhost, opens Smara's own privacy page in the cloud browser,
sends a webhook call with a wrong signature (refused before anything is read), builds the instructions for a few accounts (reads only), runs one tiny job in the code sandbox,
and makes a few model calls with the full tool list and both effort settings, so a tool the provider refuses or a broken
effort setting shows here instead of in every real chat. Exit code 1 when anything failed.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from types import SimpleNamespace

import httpx

BASE = "http://127.0.0.1:8080"
ACCOUNTS = 5            # most recently active accounts whose instructions are built
MIN_PROMPT_CHARS = 5000


class Report:
    def __init__(self):
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((name, bool(ok), detail))
        print(f"  {'ok  ' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}", flush=True)

    @property
    def failed(self) -> list[str]:
        return [n for n, ok, _ in self.rows if not ok]


async def pages(r: Report) -> None:
    async with httpx.AsyncClient(base_url=BASE, timeout=20) as http:
        h = await http.get("/healthz")
        r.add("health page", h.status_code == 200 and h.json().get("ok") is True, f"HTTP {h.status_code}")
        for path in ("/", "/privacy", "/terms"):
            p = await http.get(path)
            r.add(f"page {path}", p.status_code == 200 and len(p.text) > 500, f"HTTP {p.status_code}, {len(p.text)} chars")
        v = await http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "release-check-wrong", "hub.challenge": "x"})
        r.add("webhook refuses a wrong verify token", v.status_code == 403, f"HTTP {v.status_code}")
        w = await http.post("/webhook", content=b'{"entry": []}', headers={"x-hub-signature-256": "sha256=00",
                                                                           "content-type": "application/json"})
        r.add("webhook refuses a wrong signature", w.status_code == 401, f"HTTP {w.status_code}")
        d = await http.get("/desktop/update/windows/x86_64/0.0.1")
        r.add("desktop update feed", d.status_code in (200, 204), f"HTTP {d.status_code}")


async def instructions(r: Report, app) -> str:
    """Builds the instructions for the most recently active accounts, as a new run would; returns the owner's own (for the
    model check) or ''. A crash here would fail every chat of that account."""
    from src import tenants
    from src.agent.prompt import build_system
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            "SELECT id FROM tenants WHERE owner_last_active_at IS NOT NULL ORDER BY owner_last_active_at DESC LIMIT %s",
            (ACCOUNTS,))).fetchall()
    admins = set(app.state.settings.admin_whatsapp_numbers)
    own, sizes = "", []
    for row in rows:
        t = await tenants.by_id(app.state.pool, str(row["id"]))
        try:
            started = time.monotonic()
            text = await build_system(app, t, "TRUSTED", None, query="what can you do")
            sizes.append(f"{len(text) // 1000}k chars in {time.monotonic() - started:.1f}s")
            if len(text) < MIN_PROMPT_CHARS:
                r.add("instructions build", False, f"only {len(text)} characters for one account")
                return ""
            if t.owner_phone in admins:
                own = text
        except Exception as e:
            r.add("instructions build", False, f"{type(e).__name__}: {str(e)[:200]}")
            return ""
    r.add("instructions build", True, f"{len(rows)} accounts: {', '.join(sizes)}")
    return own


async def sandbox(r: Report, settings) -> None:
    from src.box.sandbox import Sandbox
    sb = Sandbox(settings.sandbox_jobs_dir, settings.sandbox_mode)
    started = time.monotonic()
    out = await sb.run("print(6 * 7)", {}, timeout_s=30)
    r.add("code sandbox runs a job", "42" in json.dumps(out) and not out.get("error"),
          f"{time.monotonic() - started:.1f}s {str(out.get('error') or '')[:120]}")


BROWSER_PAGE = "/privacy"     # Smara's own public page: the check never opens anyone else's site


async def browser(r: Report, app) -> None:
    """Opens one of Smara's own pages in the cloud browser through the very code a chat step and an approved click use
    (agent_loop._execute, actions.execute_approved), with the same classes the app builds. On 24 Dec 2026 a setting the app
    sent was refused one layer down and every browser step failed for 15 hours, while tests with stand-in browsers passed and
    this check opened no page."""
    from urllib.parse import urlsplit
    from uuid import uuid4

    from src.agent import actions
    from src.agent.policy import SessionCtx
    from src.agent_loop import _execute
    from src.bridge.device import BrowserRouter
    from src.box.browser_session import BrowserSessions
    from src.desktop_updates import DEFAULT_BASE

    base = urlsplit(app.state.settings.public_base_url or DEFAULT_BASE)
    url = f"{base.scheme}://{base.netloc}{BROWSER_PAGE}"
    app.state.browsers = BrowserRouter(app.state.pool, BrowserSessions(store=None))     # as src.main, with no saved sign-ins
    ctx = SessionCtx(id=f"release-check-{uuid4()}", tenant_id="", trust="TRUSTED")
    started = time.monotonic()
    try:
        opened = await _execute(app, ctx, None, "browser_step", {"action": "navigate", "url": url})
        read = await actions.execute_approved(app, ctx, None, "browser_step", {"action": "read"}) \
            if isinstance(opened, dict) and not opened.get("error") else {}
        words = len(str((read or {}).get("text") or ""))
        problem = (opened or {}).get("error") or (read or {}).get("error") or ("" if words > 200 else f"only {words} characters read")
        r.add("cloud browser opens a page (chat step and approved step)", not problem,
              f"{time.monotonic() - started:.1f}s" + (f", {str(problem)[:200]}" if problem else f", {words} characters"))
    except Exception as e:
        r.add("cloud browser opens a page (chat step and approved step)", False, f"{type(e).__name__}: {str(e)[:200]}")
    finally:
        try:
            await app.state.browsers.close_all()
        except Exception:
            pass


async def model(r: Report, llm, system: str) -> None:
    from src.agent import tools
    from src.agent_loop import CAREFUL_EFFORT
    system = system or "You are Smara, an AI assistant. This is an automatic check after a release."
    ask = [{"role": "system", "content": system},
           {"role": "user", "content": "[automatic release check] Reply with the single word OK. Call no tool."}]
    for name, tool_list, effort in (("full tool list, usual effort", tools.TOOLS, None),
                                    ("core tools, careful effort", tools.CORE_TOOLS, CAREFUL_EFFORT)):
        started = time.monotonic()
        try:
            msg = await llm.chat(ask, tool_list, allow_fallback=False, **({"effort": effort} if effort else {}))
            ok = bool((msg.get("content") or "").strip() or msg.get("tool_calls"))
            r.add(f"model answers ({name})", ok, f"{time.monotonic() - started:.1f}s, {len(tool_list)} tools")
        except Exception as e:
            r.add(f"model answers ({name})", False, f"{type(e).__name__}: {str(e)[:200]}")
    try:
        out = await llm.json('Answer with JSON only: {"ok": true}', "release check")
        r.add("quick model answers JSON", isinstance(out, dict), str(out)[:80])
    except Exception as e:
        r.add("quick model answers JSON", False, f"{type(e).__name__}: {str(e)[:200]}")


async def main() -> int:
    from src.bridge.continuum import ContinuumClient
    from src.config import load_settings
    from src.db import open_pool
    from src.loop.llm import LLM

    s = load_settings()
    r = Report()
    print("release check", flush=True)
    await pages(r)
    pool = await open_pool(s.database_url)
    continuum = ContinuumClient(s.continuum_url, s.continuum_api_key)
    llm = LLM(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_reasoning_model, agent_model=s.llm_agent_model,
              max_concurrency=1, fallback_model=s.llm_fallback_model, fallback_on_busy=False, api_keys=s.llm_keys(),
              reasoning_effort=s.llm_reasoning_effort)
    app = SimpleNamespace(state=SimpleNamespace(pool=pool, settings=s, continuum=continuum, llm=llm, bg=set(), browsers=None))
    try:
        own = await instructions(r, app)
        await sandbox(r, s)
        await browser(r, app)
        if llm.enabled:
            await model(r, llm, own)
        else:
            r.add("model configured", False, "LLM_BASE_URL is not set")
    finally:
        await llm.aclose()
        await continuum.aclose()
        await pool.close()
    print(f"release check: {len(r.rows) - len(r.failed)} ok, {len(r.failed)} failed" + (f" ({', '.join(r.failed)})" if r.failed else ""),
          flush=True)
    return 1 if r.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
