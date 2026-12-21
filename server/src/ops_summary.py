"""The Smara section of the private Syntarus operator dashboard.

The Syntarus console (MemoryOS) asks for this once a minute at most, with a shared token, and shows it in its own section next
to the Continuum numbers. Metadata only: counts, times, names of accounts, status of runs. Never message text, files, memory
contents, phone numbers (only the last four digits), tokens or keys.
"""
import re


from src import health_watch

MAX_ACCOUNTS = 200
MAX_RUNS = 40
# What the model costs, in rupees per million tokens (GLM-5.3 on Sarvam): cached input is a sixth of the normal price. Prompt
# tokens are counted with the cached ones inside them. A guide for pricing and decisions, not an invoice.
PRICE_IN, PRICE_CACHED, PRICE_OUT = 126.0, 20.0, 390.0
COST_INR = (f"(((l.prompt_tokens - l.cached_tokens) * {PRICE_IN} + l.cached_tokens * {PRICE_CACHED} "
            f"+ l.completion_tokens * {PRICE_OUT}) / 1000000.0)")
# Model calls Smara for Windows made through this server (people signed in to Smara with no AI key of their own). Every other
# call is Smara hosted: WhatsApp, Telegram and the jobs behind them.
DESKTOP_CALL = "l.caller IN ('desktop', 'desktop-picture')"


def _tail(phone: str | None) -> str:
    """'telegram' for an account that has no phone number, else the last four digits."""
    if not phone or re.match(r"^tg\d+$", phone):
        return "Telegram only"
    return "…" + re.sub(r"\D", "", phone)[-4:]


def _surface(rows, name: str) -> dict:
    row = next((dict(r) for r in rows if r["surface"] == name), None) or {
        "calls": 0, "accounts": 0, "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_inr": 0}
    row.pop("surface", None)
    return {**row, "cost_inr": float(row["cost_inr"])}


async def build(pool, days: int, health: dict) -> dict:
    days = max(1, min(int(days), 90))
    window = f"now() - make_interval(days => {days})"
    async with pool.connection() as conn:
        async def one(sql, *a):
            return await (await conn.execute(sql, a)).fetchone()

        async def many(sql, *a):
            return await (await conn.execute(sql, a)).fetchall()

        totals = await one(f"""
            SELECT (SELECT count(*) FROM tenants) AS accounts,
                   (SELECT count(*) FROM tenants WHERE created_at > {window}) AS new_accounts,
                   (SELECT count(DISTINCT tenant_id) FROM chat_messages WHERE role = 'owner' AND created_at > {window}) AS active_accounts,
                   (SELECT count(*) FROM tenants WHERE telegram_chat_id IS NOT NULL) AS on_telegram,
                   (SELECT count(*) FROM tenants WHERE owner_phone !~ '^tg[0-9]+$') AS with_phone,
                   (SELECT count(*) FROM chat_messages WHERE role = 'owner' AND created_at > {window}) AS owner_messages,
                   (SELECT count(*) FROM chat_messages WHERE role = 'smara' AND created_at > {window}) AS smara_messages,
                   (SELECT count(*) FROM owner_skills) AS skills,
                   (SELECT count(DISTINCT tenant_id) FROM owner_skills) AS accounts_with_skills""")
        llm = await one(f"""SELECT count(*) AS calls, coalesce(sum(prompt_tokens), 0) AS prompt_tokens,
                                   coalesce(sum(completion_tokens), 0) AS completion_tokens,
                                   coalesce(sum(total_tokens), 0) AS total_tokens
                              FROM llm_usage WHERE created_at > {window}""")
        by_model = await many(f"""SELECT model, count(*) AS calls, coalesce(sum(total_tokens), 0) AS tokens
                                    FROM llm_usage WHERE created_at > {window} GROUP BY model ORDER BY tokens DESC LIMIT 8""")
        runs = await many(f"""SELECT status, count(*) AS n FROM agent_sessions
                               WHERE created_at > {window} AND trust = 'TRUSTED' GROUP BY status""")
        waitlist = await one("""SELECT count(*) FILTER (WHERE invited_at IS NULL) AS waiting,
                                       count(*) FILTER (WHERE invited_at IS NOT NULL) AS invited FROM waitlist""")
        invites = await one("""SELECT count(*) FILTER (WHERE revoked_at IS NULL AND uses < max_uses
                                                         AND (expires_at IS NULL OR expires_at > now())) AS open,
                                      count(*) FILTER (WHERE uses >= max_uses) AS used,
                                      count(*) FILTER (WHERE revoked_at IS NOT NULL) AS revoked FROM invite_codes""")
        invite_links = await many("""
            SELECT i.label, i.created_at, i.expires_at, i.uses, i.max_uses,
                   CASE WHEN i.revoked_at IS NOT NULL THEN 'revoked'
                        WHEN i.uses >= i.max_uses THEN 'used'
                        WHEN i.expires_at IS NOT NULL AND i.expires_at <= now() THEN 'expired'
                        ELSE 'open' END AS status,
                   j.name AS joined_name, j.created_at AS joined_at, '…' || right(i.code, 3) AS code_tail
              FROM invite_codes i LEFT JOIN LATERAL (SELECT t.name, t.created_at FROM tenants t
                                                      WHERE t.joined_with_code = i.code ORDER BY t.created_at LIMIT 1) j ON true
             ORDER BY i.created_at DESC LIMIT 40""")
        daily = await many(f"""
            SELECT d::date AS day,
                   coalesce(m.owner_messages, 0) AS owner_messages, coalesce(m.smara_messages, 0) AS smara_messages,
                   coalesce(m.active, 0) AS active_accounts, coalesce(u.tokens, 0) AS tokens, coalesce(u.calls, 0) AS calls,
                   coalesce(u.desktop_tokens, 0) AS desktop_tokens, coalesce(f.checks, 0) AS desktop_update_checks,
                   coalesce(p.jobs, 0) AS pc_jobs, coalesce(i.installs, 0) AS desktop_installs
              FROM generate_series(date_trunc('day', now()) - make_interval(days => {days - 1}), date_trunc('day', now()), '1 day') d
              LEFT JOIN (SELECT date_trunc('day', created_at) AS day,
                                count(*) FILTER (WHERE role = 'owner') AS owner_messages,
                                count(*) FILTER (WHERE role = 'smara') AS smara_messages,
                                count(DISTINCT tenant_id) FILTER (WHERE role = 'owner') AS active
                           FROM chat_messages WHERE created_at > {window} GROUP BY 1) m ON m.day = d
              LEFT JOIN (SELECT date_trunc('day', created_at) AS day, sum(total_tokens) AS tokens, count(*) AS calls,
                                sum(total_tokens) FILTER (WHERE {DESKTOP_CALL}) AS desktop_tokens
                           FROM llm_usage l WHERE created_at > {window} GROUP BY 1) u ON u.day = d
              LEFT JOIN (SELECT day, sum(n) AS checks FROM desktop_feed_counts WHERE kind = 'update_check' GROUP BY 1) f ON f.day = d::date
              LEFT JOIN (SELECT day, count(*) AS installs FROM desktop_install_days GROUP BY 1) i ON i.day = d::date
              LEFT JOIN (SELECT date_trunc('day', created_at) AS day, count(*) AS jobs
                           FROM pc_tasks WHERE created_at > {window} GROUP BY 1) p ON p.day = d
             ORDER BY d""")
        accounts = await many(f"""
            SELECT t.id, t.name, t.owner_phone, t.owner_last_channel AS channel, t.joined_with_code, t.created_at,
                   t.limits_exempt,
                   (SELECT max(created_at) FROM chat_messages c WHERE c.tenant_id = t.id AND c.role = 'owner') AS last_active,
                   (SELECT count(*) FROM chat_messages c WHERE c.tenant_id = t.id AND c.role = 'owner' AND c.created_at > {window}) AS messages,
                   (SELECT count(*) FROM chat_messages c WHERE c.tenant_id = t.id AND c.role = 'owner') AS messages_total,
                   (SELECT coalesce(sum(total_tokens), 0) FROM llm_usage l WHERE l.tenant_id = t.id AND l.created_at > {window}) AS tokens,
                   (SELECT coalesce(sum(total_tokens), 0) FROM llm_usage l WHERE l.tenant_id = t.id AND l.created_at > {window}
                       AND {DESKTOP_CALL}) AS desktop_tokens,
                   (SELECT count(*) FROM owner_desktop_tokens d WHERE d.tenant_id = t.id AND d.revoked_at IS NULL) AS desktop_apps,
                   (SELECT max(last_seen_at) FROM owner_desktop_tokens d WHERE d.tenant_id = t.id AND d.revoked_at IS NULL) AS desktop_last_seen,
                   (SELECT count(*) FROM pc_tasks p WHERE p.tenant_id = t.id AND p.created_at > {window}) AS pc_jobs,
                   (SELECT round(coalesce(sum({COST_INR}), 0)::numeric, 2) FROM llm_usage l WHERE l.tenant_id = t.id AND l.created_at > {window}) AS cost_inr,
                   coalesce(nullif((SELECT role FROM owner_prefs p WHERE p.tenant_id = t.id), ''), 'unknown') AS person_role,
                   (SELECT count(*) FROM agent_sessions s WHERE s.tenant_id = t.id AND s.trust = 'TRUSTED' AND s.created_at > {window}) AS runs,
                   (SELECT count(*) FROM agent_sessions s WHERE s.tenant_id = t.id AND s.status = 'FAILED' AND s.created_at > {window}) AS failed_runs,
                   (SELECT count(*) FROM owner_skills k WHERE k.tenant_id = t.id) AS skills
              FROM tenants t ORDER BY last_active DESC NULLS LAST, t.created_at DESC LIMIT {MAX_ACCOUNTS}""")
        # Who comes back, and what each kind of person costs. "Returned" = wrote on two different days. Staff and testers (limits
        # exempt) are left out, and so are accounts that never wrote.
        by_role = await many(f"""
            WITH per AS (
              SELECT coalesce(nullif(p.role, ''), 'unknown') AS role,
                     (SELECT count(DISTINCT (c.created_at AT TIME ZONE 'Asia/Kolkata')::date) FROM chat_messages c
                       WHERE c.tenant_id = t.id AND c.role = 'owner') AS days,
                     (SELECT count(*) FROM chat_messages c WHERE c.tenant_id = t.id AND c.role = 'owner'
                         AND c.created_at > {window}) AS messages,
                     (SELECT coalesce(sum({COST_INR}), 0) FROM llm_usage l WHERE l.tenant_id = t.id
                         AND l.created_at > {window}) AS cost
                FROM tenants t LEFT JOIN owner_prefs p ON p.tenant_id = t.id WHERE NOT t.limits_exempt)
            SELECT role, count(*) FILTER (WHERE days >= 1) AS accounts, count(*) FILTER (WHERE days >= 2) AS returned,
                   coalesce(sum(messages), 0) AS messages, round(coalesce(sum(cost), 0)::numeric, 2) AS cost_inr
              FROM per GROUP BY role HAVING count(*) FILTER (WHERE days >= 1) > 0 ORDER BY accounts DESC""")
        # How people came in, and how many of them ever wrote after the welcome: the number the welcome is judged by.
        by_route = await many(f"""
            WITH per AS (
              SELECT CASE WHEN left(t.owner_phone, 2) = 'tg' THEN 'telegram' WHEN t.joined_with_code IS NOT NULL THEN 'invite'
                          ELSE 'waitlist_or_open' END AS route,
                     (SELECT count(DISTINCT (c.created_at AT TIME ZONE 'Asia/Kolkata')::date) FROM chat_messages c
                       WHERE c.tenant_id = t.id AND c.role = 'owner') AS days
                FROM tenants t WHERE NOT t.limits_exempt AND t.created_at > {window})
            SELECT route, count(*) AS joined, count(*) FILTER (WHERE days >= 1) AS wrote, count(*) FILTER (WHERE days >= 2) AS returned
              FROM per GROUP BY route ORDER BY joined DESC""")
        cost = await one(f"""SELECT round(coalesce(sum({COST_INR}), 0)::numeric, 2) AS cost_inr FROM llm_usage l
                              WHERE l.created_at > {window}""")
        by_surface = await many(f"""
            SELECT CASE WHEN {DESKTOP_CALL} THEN 'desktop' ELSE 'hosted' END AS surface, count(*) AS calls,
                   count(DISTINCT l.tenant_id) AS accounts,
                   coalesce(sum(l.prompt_tokens), 0) AS prompt_tokens, coalesce(sum(l.completion_tokens), 0) AS completion_tokens,
                   coalesce(sum(l.total_tokens), 0) AS total_tokens, round(coalesce(sum({COST_INR}), 0)::numeric, 2) AS cost_inr
              FROM llm_usage l WHERE l.created_at > {window} GROUP BY 1""")
        desktop = await one(f"""
            SELECT (SELECT count(*) FROM owner_desktop_tokens WHERE revoked_at IS NULL) AS signed_in_apps,
                   (SELECT count(DISTINCT tenant_id) FROM owner_desktop_tokens WHERE revoked_at IS NULL) AS accounts,
                   (SELECT count(*) FROM owner_desktop_tokens WHERE revoked_at IS NULL AND last_seen_at > now() - interval '1 day') AS seen_today,
                   (SELECT count(*) FROM owner_desktop_tokens WHERE revoked_at IS NULL AND last_seen_at > now() - interval '7 days') AS seen_week,
                   (SELECT count(*) FROM owner_desktop_tokens WHERE created_at > {window}) AS new_sign_ins,
                   (SELECT count(*) FROM bridge_devices WHERE revoked_at IS NULL) AS linked_pcs,
                   (SELECT count(*) FROM bridge_devices WHERE revoked_at IS NULL AND last_seen_at > now() - interval '1 day') AS pcs_seen_today,
                   (SELECT count(*) FROM pc_tasks WHERE created_at > {window}) AS pc_jobs,
                   (SELECT count(*) FROM pc_tasks WHERE created_at > {window} AND status = 'done') AS pc_jobs_done,
                   (SELECT count(*) FROM pc_tasks WHERE created_at > {window} AND status IN ('failed', 'expired')) AS pc_jobs_failed,
                   (SELECT count(*) FROM desktop_voice_clips WHERE created_at > {window}) AS voice_clips,
                   (SELECT coalesce(sum(chars), 0) FROM desktop_voice_speech WHERE created_at > {window} AND ok) AS voice_spoken_chars""")
        feed = await many(f"""SELECT kind, coalesce(sum(n), 0) AS n FROM desktop_feed_counts
                               WHERE day > (now() - make_interval(days => {days}))::date GROUP BY kind""")
        feed_today = await many("""SELECT kind, coalesce(sum(n), 0) AS n FROM desktop_feed_counts WHERE day = current_date GROUP BY kind""")
        feed_all = await many("""SELECT kind, coalesce(sum(n), 0) AS n FROM desktop_feed_counts WHERE starts_with(kind, 'android') GROUP BY kind""")
        android = await one(f"""
            SELECT (SELECT count(*) FROM app_devices WHERE revoked_at IS NULL) AS signed_in_phones,
                   (SELECT count(DISTINCT tenant_id) FROM app_devices WHERE revoked_at IS NULL) AS accounts,
                   (SELECT count(DISTINCT tenant_id) FROM app_devices) AS accounts_ever,
                   (SELECT count(*) FROM app_devices WHERE revoked_at IS NULL AND last_seen_at > now() - interval '1 day') AS seen_today,
                   (SELECT count(*) FROM app_devices WHERE revoked_at IS NULL AND last_seen_at > now() - interval '7 days') AS seen_week,
                   (SELECT count(*) FROM app_devices WHERE created_at > {window}) AS new_sign_ins,
                   (SELECT count(*) FROM chat_messages WHERE channel = 'app' AND role = 'owner' AND created_at > {window}) AS messages""")
        phone_versions = await many("""SELECT coalesce(app_version, 'before 0.3.0') AS version, count(*) AS phones FROM app_devices
                                        WHERE revoked_at IS NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 8""")
        phones = await many(f"""
            SELECT d.name, d.app_version, d.created_at, d.last_seen_at, d.revoked_at IS NOT NULL AS signed_out,
                   t.name AS account, t.owner_phone,
                   (SELECT count(*) FROM chat_messages m WHERE m.tenant_id = d.tenant_id AND m.channel = 'app' AND m.role = 'owner'
                       AND m.created_at > {window}) AS messages
              FROM app_devices d JOIN tenants t ON t.id = d.tenant_id
             ORDER BY d.revoked_at IS NOT NULL, d.last_seen_at DESC LIMIT {MAX_ACCOUNTS}""")
        versions = await many("""SELECT version, sum(n) AS checks FROM desktop_feed_counts
                                  WHERE kind = 'update_check' AND day > current_date - 7 GROUP BY version
                                  ORDER BY string_to_array(version, '.')::int[] DESC LIMIT 8""")
        installs = await one(f"""
            SELECT (SELECT count(*) FROM desktop_installs) AS total,
                   (SELECT count(*) FROM desktop_installs WHERE first_seen > (now() - make_interval(days => {days}))::date) AS new_installs,
                   (SELECT count(*) FROM desktop_install_days WHERE day = current_date) AS today,
                   (SELECT count(DISTINCT install_id) FROM desktop_install_days WHERE day > current_date - 7) AS week,
                   (SELECT count(DISTINCT install_id) FROM desktop_install_days
                     WHERE day > (now() - make_interval(days => {days}))::date) AS in_window,
                   (SELECT count(*) FROM desktop_installs WHERE channel = 'store') AS store,
                   (SELECT count(*) FROM desktop_installs WHERE channel = 'direct') AS direct""")
        install_versions = await many("""SELECT version, count(*) AS installs FROM desktop_installs
                                          WHERE last_seen > current_date - 7 GROUP BY version
                                          ORDER BY string_to_array(version, '.')::int[] DESC LIMIT 8""")
        desktop_apps = await many(f"""
            SELECT d.name, d.created_at, d.last_seen_at, t.name AS account, t.owner_phone, d.revoked_at IS NOT NULL AS signed_out
              FROM owner_desktop_tokens d JOIN tenants t ON t.id = d.tenant_id
             ORDER BY d.revoked_at IS NOT NULL, d.last_seen_at DESC NULLS LAST LIMIT {MAX_ACCOUNTS}""")
        recent = await many(f"""
            SELECT s.created_at, s.updated_at, s.channel, s.trigger, s.trust, s.status, s.steps, t.name,
                   (SELECT coalesce(sum(total_tokens), 0) FROM llm_usage l WHERE l.session_id = s.id) AS tokens
              FROM agent_sessions s JOIN tenants t ON t.id = s.tenant_id
             WHERE s.trust <> 'UNTRUSTED' ORDER BY s.created_at DESC LIMIT {MAX_RUNS}""")
        events = await many("""
            SELECT o.created_at, o.kind, o.status, t.name FROM outbound_messages o JOIN tenants t ON t.id = o.tenant_id
             WHERE o.status IN ('failed', 'held') ORDER BY o.created_at DESC LIMIT 15""")

    return {
        "scope": "operator_metadata_only",
        "days": days,
        "totals": dict(totals),
        "llm": {**dict(llm), "cost_inr": float(cost["cost_inr"]), "by_model": [dict(r) for r in by_model],
                "by_surface": {s: _surface(by_surface, s) for s in ("hosted", "desktop")}},
        "desktop": {**dict(desktop),
                    "feed": {r["kind"]: int(r["n"]) for r in feed if not r["kind"].startswith("android")},
                    "feed_today": {r["kind"]: int(r["n"]) for r in feed_today if not r["kind"].startswith("android")},
                    "installs": {**dict(installs),
                                 "versions_week": [{"version": r["version"], "installs": r["installs"]} for r in install_versions]},
                    "versions_week": [{"version": r["version"], "checks": int(r["checks"])} for r in versions],
                    "apps": [{"name": a["name"], "account": a["account"], "contact": _tail(a["owner_phone"]),
                              "created_at": a["created_at"], "last_seen": a["last_seen_at"], "signed_out": a["signed_out"]}
                             for a in desktop_apps]},
        # Smara for Android outside the Play Store: downloads and app opens are anonymous counts (any phone, signed in or
        # not); phones are the signed-in ones, with the app version each last reported.
        "android": {**dict(android),
                    "downloads": {"all_time": next((int(r["n"]) for r in feed_all if r["kind"] == "android_download"), 0),
                                  "in_window": next((int(r["n"]) for r in feed if r["kind"] == "android_download"), 0),
                                  "today": next((int(r["n"]) for r in feed_today if r["kind"] == "android_download"), 0)},
                    "page_views": {"in_window": next((int(r["n"]) for r in feed if r["kind"] == "android_page"), 0),
                                   "today": next((int(r["n"]) for r in feed_today if r["kind"] == "android_page"), 0)},
                    "app_opens": {"in_window": next((int(r["n"]) for r in feed if r["kind"] == "android_open"), 0),
                                  "today": next((int(r["n"]) for r in feed_today if r["kind"] == "android_open"), 0)},
                    "versions": [{"version": r["version"], "phones": r["phones"]} for r in phone_versions],
                    "phones": [{"name": p["name"], "account": p["account"], "contact": _tail(p["owner_phone"]),
                                "version": p["app_version"], "messages": p["messages"], "created_at": p["created_at"],
                                "last_seen": p["last_seen_at"], "signed_out": p["signed_out"]} for p in phones]},
        "by_role": [{"role": r["role"], "accounts": r["accounts"], "returned": r["returned"],
                     "return_rate": round(r["returned"] / r["accounts"], 2), "messages": r["messages"],
                     "cost_inr": float(r["cost_inr"]), "cost_per_account_inr": round(float(r["cost_inr"]) / r["accounts"], 2)}
                    for r in by_role],
        "by_route": [{"route": r["route"], "joined": r["joined"], "wrote": r["wrote"], "returned": r["returned"],
                      "wrote_rate": round(r["wrote"] / r["joined"], 2), "return_rate": round(r["returned"] / r["joined"], 2)}
                     for r in by_route],
        "runs": {r["status"]: r["n"] for r in runs},
        "waitlist": dict(waitlist),
        "invites": dict(invites),
        "invite_links": [dict(r) for r in invite_links],
        "daily": [{**dict(r), "day": r["day"].isoformat()} for r in daily],
        "accounts": [{**{k: v for k, v in dict(a).items() if k not in ("id", "owner_phone")},
                      "account": str(a["id"])[:8], "contact": _tail(a["owner_phone"]), "cost_inr": float(a["cost_inr"])} for a in accounts],
        "recent_runs": [{**dict(r), "seconds": max(0, round((r["updated_at"] - r["created_at"]).total_seconds()))} for r in recent],
        "delivery_problems": [dict(r) for r in events],
        "errors": health_watch.snapshot(),
        "health": health,
        "privacy": {"message_text_included": False, "files_included": False, "phone_numbers": "last four digits only"},
    }
