import asyncio
from contextlib import asynccontextmanager

import hmac
import logging
import os

from fastapi import FastAPI, HTTPException, Request, Response

from src.agent import claim_check, memory_pass, prompt, triage
from src.bridge.continuum import ContinuumClient
from src.bridge.outbox import stats as outbox_stats
from src.config import load_settings
from src.db import migrate, open_pool
from src.accounts.google import router as google_router
from src.ingest.connect import router as connect_router
from src.ingest.legal import router as legal_router
from src.ingest.connect import token_for_number
from src.ingest.telegram import TelegramClient
from src.ingest.telegram import router as telegram_router
from src.ingest.webhook import router
from src.bridge.device import BrowserRouter
from src import health_watch
from src.bridge.device_api import router as device_router
from src.bridge.llm_proxy import router as desktop_llm_router
from src.bridge.stt import router as desktop_stt_router
from src.bridge.tts import router as desktop_tts_router
from src.bridge.pc_files import router as pc_files_router
from src.bridge.pc_send import router as pc_send_router
from src.box.signin_link import router as signin_router
from src.accounts.swiggy import router as swiggy_router
from src.bridge.pc_tasks import router as pc_tasks_router
from src.bridge.pc_reports import router as pc_reports_router
from src.bridge.pc_schedule import router as pc_schedule_router
from src.phone.api import router as phone_router
from src.desktop_updates import router as desktop_updates_router
from src.android_releases import router as android_releases_router
from src.box.browser_session import BrowserSessions, keep_private
from src.box.saved_sites import SavedSites
from src.box.sandbox import Sandbox
from src.loop.llm import LLM
from src.agent_loop import meter as _meter
from src.loop.pay import router as pay_router
from src.loop import restart
from src.loop.scheduler import run_forever
from src.loop.whatsapp import WhatsAppClient


TELEGRAM_MENU = [("help", "What Smara can do"), ("style", "Reply language and length"), ("digest", "Today's summary"),
                 ("skills", "Your saved skills"), ("files", "Files you sent")]


async def _telegram_menu(tg) -> None:
    """The '/' menu in Telegram. Best effort: a failure only means the menu is missing."""
    try:
        await tg.set_commands(TELEGRAM_MENU)
    except Exception:
        import logging
        logging.getLogger(__name__).info("telegram command menu not set")


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = load_settings()
    app.state.settings = s
    app.state.pool = await open_pool(s.database_url)
    await migrate(app.state.pool)
    app.state.continuum = ContinuumClient(s.continuum_url, s.continuum_api_key)
    app.state.wa = WhatsAppClient(s.wa_phone_number_id, s.wa_access_token,
                                  token_for=lambda n: token_for_number(app.state.pool, n))   # shops' own numbers
    app.state.llm = LLM(s.llm_base_url, s.llm_api_key, s.llm_model, s.llm_reasoning_model,
                        agent_model=s.llm_agent_model, max_concurrency=s.llm_max_concurrency,
                        agent_rpm=s.llm_agent_rpm, fallback_model=s.llm_fallback_model,
                        agent_burst=s.llm_agent_burst, fallback_on_busy=s.llm_fallback_on_busy,
                        api_keys=s.llm_keys(), reasoning_effort=s.llm_reasoning_effort)
    app.state.llm.meter = lambda t, sid, u: _meter(app.state.pool, t, sid, u)     # the JSON calls count too
    app.state.bg = set()
    # Saved sign-ins are kept encrypted in the vault; without a vault key the browser keeps nothing of the person's.
    app.state.browsers = BrowserRouter(app.state.pool, BrowserSessions(store=SavedSites(app.state.pool) if _vault_ready() else None))   # Smara's own cloud browser; the owner's PC is reached only through run_on_pc
    keep_private(s.owner_files_dir, os.environ.get("BROWSER_PROFILE_ROOT", ""))
    app.state.sandbox = Sandbox(s.sandbox_jobs_dir, s.sandbox_mode)
    app.state.tg = TelegramClient(s.telegram_bot_token) if s.telegram_bot_token else None
    health_watch.install()                 # counts logged exceptions for the hourly ops report
    if app.state.tg is not None:
        app.state.bg.add(asyncio.create_task(_telegram_menu(app.state.tg)))
    try:
        await restart.recover(app)          # answer what the last restart cut off
    except Exception:
        logging.getLogger(__name__).exception("could not take up unfinished work after the restart")
    ticker = asyncio.create_task(run_forever(app))
    yield
    ticker.cancel()
    await restart.stop_work(app)        # before anything it uses is closed: a run that fails on a closed connection would be given up on
    await app.state.browsers.close_all()
    if app.state.tg:
        await app.state.tg.aclose()
    await app.state.llm.aclose()
    await app.state.wa.aclose()
    await app.state.continuum.aclose()
    await app.state.pool.close()


def _vault_ready() -> bool:
    from src.vault import master_keys
    try:
        return bool(master_keys())
    except Exception:
        return False


app = FastAPI(title="Smara", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)   # no public map of the API
app.include_router(router)
app.include_router(device_router)
app.include_router(desktop_llm_router)
app.include_router(desktop_stt_router)
app.include_router(desktop_tts_router)
app.include_router(pc_tasks_router)
app.include_router(pc_reports_router)
app.include_router(pc_schedule_router)
app.include_router(phone_router)
app.include_router(pc_send_router)
app.include_router(pc_files_router)
app.include_router(signin_router)
app.include_router(google_router)
app.include_router(swiggy_router)
app.include_router(pay_router)
app.include_router(connect_router)
app.include_router(legal_router)
app.include_router(telegram_router)
app.include_router(desktop_updates_router)
app.include_router(android_releases_router)


STALE_OUTBOX_S = 1800


@app.api_route("/healthz", methods=["GET", "HEAD"])
async def healthz(response: Response):
    """200 when Postgres answers and Continuum delivery is keeping up; else 503 (for an uptime monitor).
    Counts and flags only, so the desktop app may read it from its own origin (channel status)."""
    response.headers["Access-Control-Allow-Origin"] = "*"
    try:
        ob = await outbox_stats(app.state.pool)
    except Exception:
        response.status_code = 503
        return {"ok": False, "db": False}
    st = app.state
    sandbox_ok = st.sandbox.healthy() if getattr(st, "sandbox", None) else False
    ok = ob["dead"] == 0 and ob["oldest_pending_s"] < STALE_OUTBOX_S and sandbox_ok
    if not ok:
        response.status_code = 503
    from src import clock
    async with app.state.pool.connection() as conn:
        ops = await (await conn.execute(
            """SELECT (SELECT count(*) FROM agent_tasks WHERE status = 'PENDING') tasks_pending,
                      (SELECT count(*) FROM outbound_messages WHERE status = 'held') cards_held,
                      (SELECT count(*) FROM agent_sessions WHERE status = 'FAILED' AND updated_at > now() - interval '1 hour') failed_sessions_1h,
                      (SELECT count(*) FROM outbound_messages WHERE status = 'failed' AND updated_at > now() - interval '1 hour') wa_refused_1h""")).fetchone()
    return {"ok": ok, "db": True, "outbox": ob, "sandbox": sandbox_ok, "continuum": await _continuum_probe(),
            "ops": {**ops, "quiet_hours_now": clock.is_quiet(st.settings)},
            "agent_model": st.llm.agent_model if getattr(st, "llm", None) and st.llm.enabled else None,
            "llm": getattr(getattr(st, "llm", None), "stats", None),
            "vault": _vault_ready(),
            "memory": {**prompt.memory_stats(), "pass": memory_pass.stats()},
            "claim_check": claim_check.stats(),
            "triage": triage.stats(),
            "channels": await _channels_summary(st)}


@app.get("/internal/ops/summary")
async def ops_summary_route(request: Request, days: int = 30):
    """The Smara section of the private Syntarus dashboard. Needs OPS_DASHBOARD_TOKEN as a bearer token; off when unset."""
    from src import ops_summary
    token = request.app.state.settings.ops_dashboard_token
    got = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=404)
    if not got or not hmac.compare_digest(got.encode(), token.encode()):
        raise HTTPException(status_code=401)
    probe = Response()
    health = await healthz(probe)
    health = {"ok": bool(health.get("ok")), "db": health.get("db"), "sandbox": health.get("sandbox"),
              "continuum": health.get("continuum"), "outbox": health.get("outbox"), "ops": health.get("ops"),
              "agent_model": health.get("agent_model"), "channels": health.get("channels")}
    return await ops_summary.build(request.app.state.pool, days, health)


async def _channels_summary(st) -> dict:
    """Which owner channels are set up. Flags and counts only: no names, numbers or tokens."""
    async with st.pool.connection() as conn:
        linked = (await (await conn.execute(
            "SELECT count(*) AS n FROM tenants WHERE telegram_chat_id IS NOT NULL")).fetchone())["n"]
    return {"telegram": {"bot": getattr(st, "tg", None) is not None, "owners_linked": linked},
            "whatsapp_official": {"configured": getattr(st, "wa", None) is not None}}


_probe = {"at": 0.0, "ok": None, "ms": None}


async def _continuum_probe() -> dict:
    """Read-only search against a probe scope, at most once every 5 minutes."""
    import time
    if time.monotonic() - _probe["at"] > 300 and getattr(app.state, "continuum", None):
        started = time.monotonic()
        try:
            r = await app.state.continuum._http.post("/memories/search",
                                                     json={"user_id": "smara_health", "query": "ping", "top_k": 1})
            _probe.update(ok=r.status_code == 200)
        except Exception:
            _probe.update(ok=False)
        _probe.update(at=time.monotonic(), ms=round((time.monotonic() - started) * 1000))
    return {"ok": _probe["ok"], "latency_ms": _probe["ms"]}
