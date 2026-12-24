"""The Smara section of the private Syntarus dashboard, and Smara's curiosity with someone new."""
import httpx
from test_agent_db import OWNER, env, one  # noqa: F401

from src import chatlog, ops_summary
from src.config import Settings


async def test_the_summary_counts_accounts_usage_and_runs_and_shows_no_message_text(env):
    await chatlog.record(env.pool, env.t.id, "telegram", "owner", "my secret plan: buy the building")
    await chatlog.record(env.pool, env.t.id, "telegram", "smara", "Here is a reply that must not be shown")
    base = (await one(env.pool, "select count(*) as n from tenants"))["n"]
    async with env.pool.connection() as c:
        await c.execute("INSERT INTO llm_usage (tenant_id, model, prompt_tokens, completion_tokens, total_tokens) "
                        "VALUES (%s, 'glm5.3-flash', 100, 20, 120)", (env.t.id,))
        await c.execute("INSERT INTO agent_sessions (tenant_id, trust, trigger, status, channel, steps) "
                        "VALUES (%s, 'TRUSTED', 'owner_message', 'DONE', 'telegram', 3)", (env.t.id,))
        await c.execute("INSERT INTO invite_codes (code, label) VALUES ('SMA-TEST', 'x')")
        await c.execute("INSERT INTO waitlist (phone, first_text) VALUES ('tg:77', 'hello')")
        await c.execute("INSERT INTO tenants (name, owner_phone, telegram_chat_id) VALUES ('Asha', 'tg555', 555)")
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    assert out["totals"]["accounts"] == base + 1 and out["totals"]["new_accounts"] >= 1 and out["totals"]["on_telegram"] >= 1
    assert out["totals"]["owner_messages"] == 1 and out["totals"]["smara_messages"] == 1
    assert out["llm"]["total_tokens"] == 120 and out["llm"]["by_model"][0]["model"] == "glm5.3-flash"
    assert out["runs"] == {"DONE": 1}
    assert out["waitlist"]["waiting"] == 1 and out["invites"]["open"] == 1
    assert len(out["daily"]) == 30 and out["daily"][-1]["owner_messages"] == 1
    mine = next(a for a in out["accounts"] if a["name"] == env.t.name)
    assert mine["messages"] == 1 and mine["tokens"] == 120 and mine["runs"] == 1 and mine["contact"].startswith("…")
    asha = next(a for a in out["accounts"] if a["name"] == "Asha")
    assert asha["contact"] == "Telegram only" and "owner_phone" not in asha and len(asha["account"]) == 8
    assert out["recent_runs"][0]["status"] == "DONE" and out["recent_runs"][0]["tokens"] == 0
    blob = str(out)
    assert "secret plan" not in blob and "must not be shown" not in blob and OWNER not in blob


async def test_the_summary_route_needs_the_shared_token_and_is_off_without_one():
    from src import main
    for token, header, status in (("", "Bearer x", 404), ("s3cret-token", "", 401), ("s3cret-token", "Bearer wrong", 401)):
        main.app.state.settings = Settings(ops_dashboard_token=token)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://smara.test") as http:
            r = await http.get("/internal/ops/summary", headers={"authorization": header} if header else {})
        assert r.status_code == status


async def test_a_new_person_gets_the_getting_to_know_you_instructions_and_an_old_hand_does_not(env):
    from src.agent.prompt import build_system
    text = await build_system(env.app, env.t, "TRUSTED")
    assert "This person is new to you" in text and "nothing private (no address, ID, bank details, passwords or OTPs)" in text
    for i in range(16):
        await chatlog.record(env.pool, env.t.id, "telegram", "owner", f"message {i}")
    assert "This person is new to you" not in await build_system(env.app, env.t, "TRUSTED")
    assert "This person is new to you" not in await build_system(env.app, env.t, "UNTRUSTED")


async def test_the_summary_splits_hosted_and_desktop_use_and_counts_desktop_apps(env):
    """Smara for Windows talks to this server: sign-ins, PC jobs, model calls on Smara's key, update checks. The dashboard shows
    them next to the WhatsApp/Telegram numbers, with each account's model use split between the two."""
    from types import SimpleNamespace

    from src import desktop_updates
    async with env.pool.connection() as c:
        await c.execute("INSERT INTO llm_usage (tenant_id, model, prompt_tokens, completion_tokens, total_tokens) "
                        "VALUES (%s, 'm', 100, 20, 120)", (env.t.id,))
        await c.execute("INSERT INTO llm_usage (tenant_id, model, prompt_tokens, completion_tokens, total_tokens, caller) "
                        "VALUES (%s, 'm', 300, 50, 350, 'desktop'), (%s, 'm', 10, 5, 15, 'desktop-picture')", (env.t.id, env.t.id))
        await c.execute("INSERT INTO owner_desktop_tokens (tenant_id, name, token_hash, last_seen_at) VALUES (%s, 'Shop PC', 'h1', now())",
                        (env.t.id,))
        await c.execute("INSERT INTO owner_desktop_tokens (tenant_id, name, token_hash, revoked_at) VALUES (%s, 'Old PC', 'h2', now())",
                        (env.t.id,))
        await c.execute("INSERT INTO pc_tasks (tenant_id, task, status) VALUES (%s, 'sort the invoices', 'done'), "
                        "(%s, 'print', 'failed')", (env.t.id, env.t.id))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=env.pool)))
    for kind, version in (("update_check", "0.2.53"), ("update_check", "0.2.53"), ("update_check", "0.2.52"), ("site_download", "0.2.53")):
        await desktop_updates._count(request, kind, version)
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    hosted, desk = out["llm"]["by_surface"]["hosted"], out["llm"]["by_surface"]["desktop"]
    assert hosted["total_tokens"] == 120 and desk["total_tokens"] == 365 and desk["calls"] == 2 and desk["accounts"] == 1
    d = out["desktop"]
    assert d["signed_in_apps"] == 1 and d["accounts"] == 1 and d["seen_today"] == 1 and d["new_sign_ins"] == 2
    assert d["pc_jobs"] == 2 and d["pc_jobs_done"] == 1 and d["pc_jobs_failed"] == 1
    assert d["feed"] == {"update_check": 3, "site_download": 1} and d["feed_today"]["update_check"] == 3
    assert d["versions_week"] == [{"version": "0.2.53", "checks": 2}, {"version": "0.2.52", "checks": 1}]
    assert [a["name"] for a in d["apps"]] == ["Shop PC", "Old PC"] and d["apps"][1]["signed_out"] is True
    assert OWNER not in str(d)                                    # last four digits only
    mine = next(a for a in out["accounts"] if a["name"] == env.t.name)
    assert mine["tokens"] == 485 and mine["desktop_tokens"] == 365 and mine["desktop_apps"] == 1 and mine["pc_jobs"] == 2
    assert mine["desktop_last_seen"] is not None
    today = out["daily"][-1]
    assert today["desktop_tokens"] == 365 and today["desktop_update_checks"] == 3 and today["pc_jobs"] == 2


async def test_a_feed_count_never_breaks_an_update_check():
    from types import SimpleNamespace

    from src import desktop_updates

    class Broken:
        def connection(self):
            raise RuntimeError("database down")
    await desktop_updates._count(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=Broken()))), "update_check", "0.2.53")
    await desktop_updates._count(SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())), "update_check", "0.2.53")


async def test_the_anonymous_install_count_counts_each_install_once_a_day_and_ignores_bad_input(env):
    from src import desktop_updates
    from src.main import app
    app.state.pool = env.pool
    one_id, other = "a" * 32, "b" * 32
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="https://smara.test") as http:
        for body in ({"install_id": one_id, "version": "0.2.54", "channel": "direct"},
                     {"install_id": one_id, "version": "0.2.54", "channel": "direct"},          # twice in a day = once
                     {"install_id": other.upper(), "version": "0.2.54", "channel": "store"},
                     {"install_id": "short", "version": "0.2.54", "channel": "direct"},
                     {"install_id": "c" * 32, "version": "1.2", "channel": "direct"},
                     {"install_id": "d" * 32, "version": "0.2.54", "channel": "android"}, ["not", "a", "dict"]):
            r = await http.post("/desktop/checkin", json=body)
            assert r.status_code == 204
        r = await http.post("/desktop/checkin", content=b"not json", headers={"content-type": "application/json"})
        assert r.status_code == 204
    assert desktop_updates.INSTALL_ID.match(one_id)
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    inst = out["desktop"]["installs"]
    assert inst["total"] == 2 and inst["today"] == 2 and inst["week"] == 2 and inst["new_installs"] == 2
    assert inst["store"] == 1 and inst["direct"] == 1 and inst["versions_week"] == [{"version": "0.2.54", "installs": 2}]
    assert out["daily"][-1]["desktop_installs"] == 2


async def test_the_summary_shows_android_downloads_opens_and_each_signed_in_phone(env):
    """Smara for Android outside the Play Store: anonymous downloads, page visits and app opens, and each signed-in phone with
    its account and app version. Android counts stay out of the Desktop numbers."""
    from types import SimpleNamespace

    from src import android_releases
    async with env.pool.connection() as c:
        await c.execute("INSERT INTO app_devices (tenant_id, name, token_hash, app_version) VALUES (%s, 'Pixel', 'p1', '0.3.0')",
                        (env.t.id,))
        await c.execute("INSERT INTO app_devices (tenant_id, name, token_hash, revoked_at) VALUES (%s, 'Old phone', 'p2', now())",
                        (env.t.id,))
        await c.execute("INSERT INTO chat_messages (tenant_id, channel, role, content) VALUES (%s, 'app', 'owner', 'hi')", (env.t.id,))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(pool=env.pool)))
    for kind in ("android_download", "android_download", "android_page", "android_open"):
        await android_releases._count(request, kind, "0.3.0")
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    a = out["android"]
    assert a["signed_in_phones"] == 1 and a["accounts"] == 1 and a["accounts_ever"] == 1 and a["seen_today"] == 1
    assert a["new_sign_ins"] == 2 and a["messages"] == 1
    assert a["downloads"] == {"all_time": 2, "in_window": 2, "today": 2}
    assert a["page_views"]["today"] == 1 and a["app_opens"]["in_window"] == 1
    assert a["versions"] == [{"version": "0.3.0", "phones": 1}]
    assert [(p["name"], p["version"], p["signed_out"], p["messages"]) for p in a["phones"]] == [
        ("Pixel", "0.3.0", False, 1), ("Old phone", None, True, 1)]
    assert OWNER not in str(a)
    assert not any(k.startswith("android") for k in out["desktop"]["feed"])
