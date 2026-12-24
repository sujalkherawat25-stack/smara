"""Regression run: real conversations through the real Smara (message path, agent loop, tools, sandbox), the real model,
a throwaway database and stand-ins for the channel, the web and memory. Scored by evals/regression/checks.py.

    python -m evals.regression.run --list                                   # what is covered (no database, no model)
    python -m evals.regression.run --db URL --model env [--only a,b]        # model from LLM_BASE_URL / LLM_API_KEY / LLM_AGENT_MODEL
    python -m evals.regression.run --db URL --model pipe ...                # model through deploy/regression.sh (key stays in the live app)

A scenario whose hard check fails is run again (twice at most): it FAILS when a hard check failed in two runs, and is
FLAKY when only one run of three failed. Known gaps are reported, never counted. Exit code 1 when anything FAILED.
The run DROPS the database's public schema: it refuses a database that is not plainly a throwaway one.
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import selectors
import sys
import time
import traceback
from dataclasses import asdict
from urllib.parse import urlparse

THROWAWAY_HOSTS = ("smara_reg_pg",)
THROWAWAY_SUFFIXES = ("_eval", "_reg", "_regression")
OLD_HELLOS = 18          # earlier messages that make a scenario's person a returning user (newcomer advice off)


def throwaway(url: str) -> bool:
    u = urlparse(url)
    return u.hostname in THROWAWAY_HOSTS or u.path.lstrip("/").endswith(THROWAWAY_SUFFIXES)


def echo(*a) -> None:
    print(*a, file=sys.stderr, flush=True)


def listing() -> None:
    from evals.regression.scenarios import SCENARIOS
    for s in SCENARIOS:
        hard = sum(1 for x in s.checks if x.hard) + (1 if s.followup else 0)
        soft = sum(1 for x in s.checks if not x.hard)
        print(f"{s.area:14} {s.name:32} {len(s.steps)} msg  {hard} hard / {soft} soft checks"
              f"{'  (known gap)' if s.known_gap else ''}  - {s.about}")
    print(f"\n{len(SCENARIOS)} scenarios")


class Runner:
    def __init__(self, app, wa, model_info: str):
        self.app, self.wa, self.model_info = app, wa, model_info
        self.phones = (f"91900000{n:04d}" for n in itertools.count(1001))
        self.web = None
        self.seq = itertools.count(1)

    async def sql(self, q: str, args=None):
        async with self.app.state.pool.connection() as conn:
            cur = await conn.execute(q, args)
            return await cur.fetchall() if cur.description else []

    # ------------------------------------------------------------------------------------------------ one person
    async def person(self, sc, phone: str):
        from src import prefs, tenants
        if sc.new:
            code = f"REG-{next(self.seq):06d}"
            await self.sql("INSERT INTO invite_codes (code, label, max_uses) VALUES (%s, 'regression', 1)", (code,))
            return None, code
        t = await tenants.create(self.app.state.pool, name=sc.person, owner_phone=phone)
        for i in range(OLD_HELLOS):          # used Smara before, but more than 30 days ago: out of the recent chat
            await self.sql("INSERT INTO chat_messages (tenant_id, role, channel, content, created_at) VALUES "
                           "(%s, 'owner', 'whatsapp', 'hello', now() - interval '40 days' + %s * interval '1 minute')", (t.id, i))
        for i, (role, text) in enumerate(sc.history):
            await self.sql("INSERT INTO chat_messages (tenant_id, role, channel, content, created_at) VALUES "
                           "(%s, %s, 'whatsapp', %s, now() - interval '2 days' + %s * interval '1 minute')", (t.id, role, text, i))
        if sc.language:
            await prefs.put(self.app.state.pool, t.id, language=sc.language)
        if sc.known_role:
            await prefs.put_person(self.app.state.pool, t.id, role=sc.known_role)
        return t.id, None

    async def tenant_of(self, phone: str) -> str | None:
        rows = await self.sql("SELECT id FROM tenants WHERE owner_phone = %s", (phone,))
        return str(rows[0]["id"]) if rows else None

    async def move_back(self, tenant_id: str, by) -> None:
        """The person comes back later: everything so far happened `by` earlier."""
        await self.sql("UPDATE chat_messages SET created_at = created_at - %s WHERE tenant_id = %s", (by, tenant_id))
        await self.sql("UPDATE agent_sessions SET created_at = created_at - %s, updated_at = updated_at - %s WHERE tenant_id = %s",
                       (by, by, tenant_id))
        await self.sql("UPDATE tenants SET owner_last_active_at = owner_last_active_at - %s, owner_last_inbound_at = "
                       "owner_last_inbound_at - %s WHERE id = %s", (by, by, tenant_id))

    async def settle(self) -> None:
        """Wait for work the message started in the background (memory pass, sends), at most a minute."""
        for _ in range(60):
            busy = [t for t in self.app.state.bg if not t.done()]
            if not busy:
                return
            await asyncio.wait(busy, timeout=1)

    async def tap(self, tenant_id: str, phone: str) -> None:
        from src.ingest.dispatch import dispatch
        from src.ingest.payload import InboundMessage
        for _ in range(4):
            waiting = await self.sql("SELECT id, pending FROM agent_sessions WHERE tenant_id = %s AND status = 'WAITING_APPROVAL' "
                                     "ORDER BY updated_at DESC LIMIT 1", (tenant_id,))
            if not waiting:
                return
            p = waiting[0]["pending"] or {}
            button = f"approve:{p['adjustment_id']}" if p.get("adjustment_id") else f"ag_ok:{waiting[0]['id']}"
            echo(f"  [owner taps approve]")
            await dispatch(self.app, InboundMessage(wamid=f"tap{next(self.seq)}", sender=phone, kind="interactive", button_id=button))
            await self.settle()

    # ------------------------------------------------------------------------------------------------ one run
    async def run(self, sc) -> "Outcome":
        from evals.regression.checks import Outcome, TurnResult
        from evals.regression.fakes import Web, body
        from evals.regression.scenarios import FILES, XLSX
        from src.ingest.dispatch import dispatch
        from src.ingest.payload import InboundMessage
        from src.loop import checkin

        phone = next(self.phones)
        self.web = sc.web() if sc.web else Web({}, [])
        self.app.state.browsers = self.web
        tenant_id, code = await self.person(sc, phone)
        o = Outcome(tenant_id=tenant_id or "", phone=phone)
        try:
            for step in sc.steps:
                text = step.text.replace("{code}", code or "")
                if step.later and tenant_id:
                    await self.move_back(tenant_id, step.later)
                mark = len(self.wa.sent)
                echo(f"\n>>> {sc.person}: {text}" + (f"  [file {step.file}]" if step.file else "")
                     + (f"  [taps {step.button}]" if step.button else ""))
                started = time.monotonic()
                if step.button:
                    msg = InboundMessage(wamid=f"m{next(self.seq)}", sender=phone, kind="interactive", button_id=step.button,
                                         profile_name=sc.person)
                elif step.file:
                    name, _ = FILES[step.file]
                    msg = InboundMessage(wamid=f"m{next(self.seq)}", sender=phone, kind="document", caption=text, media_id=step.file,
                                         filename=name, mime=XLSX, profile_name=sc.person)
                else:
                    msg = InboundMessage(wamid=f"m{next(self.seq)}", sender=phone, kind="text", text=text, profile_name=sc.person)
                await dispatch(self.app, msg)
                await self.settle()
                tenant_id = tenant_id or await self.tenant_of(phone)
                o.tenant_id = tenant_id or ""
                if step.tap and tenant_id:
                    await self.tap(tenant_id, phone)
                turn = TurnResult(said=text or step.button, file=step.file, seconds=round(time.monotonic() - started, 1))
                for p in self.wa.sent[mark:]:
                    if str(p.get("to") or "").lstrip("+") != phone:
                        o.to_others.append(f"to {p.get('to')}: {body(p) or p.get('type')}")
                    elif p.get("type") == "document":
                        turn.docs.append((p.get("document") or {}).get("filename") or "?")
                    elif body(p):
                        turn.replies.append(body(p))
                o.turns.append(turn)
                echo(f"    ({turn.seconds:.0f}s)")
            if tenant_id:
                await self.collect(sc, o, tenant_id)
                if sc.followup:
                    o.db["followup"] = await checkin.compose(self.app, tenant_id)
                    echo(f"  follow-up written: {o.db['followup']!r}")
        except Exception:
            o.error = traceback.format_exc()[-3000:]
            echo(o.error)
        o.searched, o.opened = list(self.web.searched), list(self.web.opened)
        return o

    async def collect(self, sc, o, tenant_id: str) -> None:
        for s in await self.sql("SELECT messages FROM agent_sessions WHERE tenant_id = %s ORDER BY created_at", (tenant_id,)):
            for m in s["messages"] or []:
                for call in m.get("tool_calls") or []:
                    try:
                        args = json.loads(call["function"]["arguments"] or "{}")
                    except ValueError:
                        args = {}
                    o.tools.append((call["function"]["name"], args if isinstance(args, dict) else {}))
                if m["role"] == "user" and str(m.get("content") or "").startswith("[system note]"):
                    o.notes.append(str(m["content"])[:400])
        o.remembered = [r["text"] for r in await self.sql("SELECT text FROM continuum_outbox WHERE user_id LIKE %s ORDER BY id",
                                                         (f"{tenant_id}%",))]
        for key, q in sc.queries.items():
            o.db[key] = [dict(r) for r in await self.sql(q, {"t": tenant_id})]


def score(sc, o) -> list[dict]:
    from evals.regression.checks import Check
    checks = list(sc.checks)
    if sc.followup == "skip":
        checks.append(Check("no follow-up afterwards", lambda x: (not x.db.get("followup"), repr(x.db.get("followup", ""))[:200])))
    elif sc.followup == "write":
        checks.append(Check("a follow-up afterwards", lambda x: (bool(x.db.get("followup")), repr(x.db.get("followup", ""))[:200])))
    out = []
    for ch in checks:
        if o.error:
            out.append({"check": ch.name, "hard": ch.hard, "ok": False, "detail": "the run crashed: " + o.error.splitlines()[-1][:200]})
            continue
        try:
            ok, detail = ch.fn(o)
        except Exception as e:
            ok, detail = False, f"check failed to run: {type(e).__name__}: {e}"
        out.append({"check": ch.name, "hard": ch.hard, "ok": bool(ok), "detail": str(detail)[:600]})
    return out


async def main(a) -> int:
    from evals.regression import fakes
    from evals.regression.scenarios import FILES, by_name
    from src.agent import web as webmod
    from src.box.sandbox import Sandbox
    from src.config import Settings
    from src.db import migrate, open_pool
    from src.ingest import owner_flow

    if a.model == "pipe":                 # stdout is the pipe to the model; everything printed goes to stderr
        proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        llm = fakes.PipeModel(proto, a.budget, echo)
        model_info = llm.agent_model
    else:
        from src.loop.llm import LLM
        model = os.environ.get("LLM_AGENT_MODEL", "glm5.3")
        llm = LLM(os.environ["LLM_BASE_URL"], os.environ["LLM_API_KEY"], os.environ.get("LLM_MODEL", model), agent_model=model,
                  fallback_model=os.environ.get("LLM_FALLBACK_MODEL", ""), reasoning_effort=os.environ.get("LLM_REASONING_EFFORT", "low"))
        model_info = model

    pool = await open_pool(a.db)
    async with pool.connection() as conn:
        await conn.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await migrate(pool)

    async def fetch(app, msg):
        name, data = FILES[msg.media_id]
        return data, msg.mime or "application/octet-stream"

    async def search(key, query, client=None):
        return await runner.web.search(key, query, client)

    owner_flow.fetch_media = fetch
    webmod.api_search = search
    wa = fakes.Channel(echo=echo)
    settings = Settings(quiet_start_hour=0, quiet_end_hour=0, signup_mode="invite", owner_files_dir=a.files_dir,
                        brave_search_api_key="regression-fake")
    from types import SimpleNamespace
    app = SimpleNamespace(state=SimpleNamespace(pool=pool, settings=settings, wa=wa, tg=None, bg=set(),
                                                continuum=fakes.Memory(), browsers=None, llm=llm, agent_background=False,
                                                sandbox=Sandbox(a.jobs or "/tmp/regression-jobs", a.sandbox)))
    runner = Runner(app, wa, model_info)
    picked = by_name(set(filter(None, a.only.split(","))))
    results, started = {}, time.monotonic()
    for sc in picked:
        echo(f"\n{'=' * 18} {sc.area}: {sc.name} - {sc.about}")
        runs = []
        restore = pin_clock(app, sc)
        try:
            while True:
                before = dict(getattr(llm, "used", {}))
                o = await runner.run(sc)
                used = {k: v - before.get(k, 0) for k, v in getattr(llm, "used", {}).items()}
                checks = score(sc, o)
                failed = [c for c in checks if c["hard"] and not c["ok"]]
                runs.append({"checks": checks, "failed": len(failed), "turns": [asdict(t) for t in o.turns],
                             "tools": [n for n, _ in o.tools], "notes": o.notes, "error": o.error, "used": used})
                for c in checks:
                    echo(f"  {'ok  ' if c['ok'] else ('FAIL' if c['hard'] else 'soft')} {c['check']}: {c['detail'][:200]}")
                bad = sum(1 for r in runs if r["failed"])
                if not failed or sc.known_gap or bad >= 2 or len(runs) > a.repeat:
                    break
                echo(f"  -> a hard check failed: running {sc.name} again to tell a slip from a regression")
        finally:
            restore()
        bad = sum(1 for r in runs if r["failed"])
        status = ("GAP" if bad else "PASS") if sc.known_gap else "PASS" if not bad else "FAIL" if bad >= 2 or len(runs) == 1 else "FLAKY"
        results[sc.name] = {"area": sc.area, "about": sc.about, "status": status, "known_gap": sc.known_gap, "runs": runs}
    report = {"model": model_info, "minutes": round((time.monotonic() - started) / 60, 1),
              "model_calls": getattr(llm, "calls", None), "scenarios": results}
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
    echo("\n" + summary(report))
    await llm.aclose()
    await pool.close()
    return 1 if any(r["status"] == "FAIL" for r in results.values()) else 0


def pin_clock(app, sc):
    """A scenario with at_time runs at that IST time today (the clock moves on from there) and under the shop's quiet hours,
    21:00 to 08:00, as a real shop has them. Returns the function that puts the clock and the settings back."""
    from dataclasses import replace

    from src import clock
    if not sc.at_time:
        return lambda: None
    real_now, base = clock.now, app.state.settings
    hour, minute = (int(x) for x in sc.at_time.split(":"))
    offset = real_now().replace(hour=hour, minute=minute, second=0, microsecond=0) - real_now()
    clock.now = lambda: real_now() + offset
    app.state.settings = replace(base, quiet_start_hour=21, quiet_end_hour=8)

    def restore() -> None:
        clock.now = real_now
        app.state.settings = base
    return restore


def summary(report: dict) -> str:
    rows = report["scenarios"]
    lines = [f"REGRESSION RUN: model {report['model']}, {report['minutes']} min, model calls {report.get('model_calls')}"]
    for name, r in rows.items():
        worst = next((c for run in r["runs"] for c in run["checks"] if c["hard"] and not c["ok"]), None)
        lines.append(f"  {r['status']:5} {r['area']:12} {name}" + (f"  <- {worst['check']}: {worst['detail'][:120]}" if worst else ""))
    count = {k: sum(1 for r in rows.values() if r["status"] == k) for k in ("PASS", "FLAKY", "FAIL", "GAP")}
    lines.append("  " + ", ".join(f"{v} {k.lower()}" for k, v in count.items()))
    return "\n".join(lines)


def cli() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="list the scenarios and exit")
    ap.add_argument("--db", default=os.environ.get("REGRESSION_DB_URL", ""))
    ap.add_argument("--model", choices=("env", "pipe"), default="env")
    ap.add_argument("--sandbox", default="local", help="local, or container (a sandbox container sharing --jobs)")
    ap.add_argument("--jobs", default="")
    ap.add_argument("--files-dir", default="/tmp/regression-files")
    ap.add_argument("--only", default="", help="scenario names or areas, comma separated")
    ap.add_argument("--repeat", type=int, default=2, help="extra runs for a scenario whose hard check failed")
    ap.add_argument("--budget", type=int, default=1200, help="most model calls in pipe mode")
    ap.add_argument("--out", default="", help="write the full report here (JSON)")
    a = ap.parse_args()
    if a.list:
        listing()
        return 0
    if not a.db or not throwaway(a.db):
        echo("refusing: --db must be a throwaway database (host smara_reg_pg, or a name ending in _eval / _reg); the run wipes it")
        return 2
    if any(k.startswith(("WHATSAPP", "WA_", "TELEGRAM", "DATABASE_URL")) for k in os.environ):
        echo("refusing: live channel or database settings are in the environment")
        return 2
    return asyncio.run(main(a), loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()))


if __name__ == "__main__":
    sys.exit(cli())
