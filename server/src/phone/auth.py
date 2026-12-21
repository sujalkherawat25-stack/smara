"""Sign in Smara for Android, and the phone's own token.

The code and the Yes / No in the person's own chat are the same as for Smara for Windows (src/bridge/login.py). What the phone
collects is different: one token (``smp_...``) that can read and write this person's chat, use voice, and see or stop their PC.
It is never accepted where a PC's tokens are, and a PC's secret cannot collect a phone's token or the other way round.
"""
import re
import secrets

from src.bridge.login import _hash
from src.bridge.login import start as start_login

SECRET_PREFIX = "sdp_"
TOKEN_PREFIX = "smp_"
MAX_PHONES = 5            # the one not used for longest is signed out when a sixth signs in


async def start(pool, name: str) -> dict | None:
    return await start_login(pool, (name or "").strip() or "Android phone", kind="phone", prefix=SECRET_PREFIX)


async def poll(pool, secret: str) -> dict:
    """pending / asked / denied / expired, or the phone's token exactly once."""
    if not secret or not secret.startswith(SECRET_PREFIX):
        return {"status": "expired"}
    async with pool.connection() as conn:
        async with conn.transaction():
            row = await (await conn.execute(
                """SELECT id, status, name, tenant_id, expires_at > now() AS live FROM desktop_logins
                    WHERE secret_hash = %s AND kind = 'phone' FOR UPDATE""", (_hash(secret),))).fetchone()
            if row is None or not row["live"] or row["status"] == "done":
                return {"status": "expired"}
            if row["status"] != "approved":
                return {"status": row["status"]}
            await conn.execute("UPDATE desktop_logins SET status = 'done' WHERE id = %s", (row["id"],))
            token = TOKEN_PREFIX + secrets.token_urlsafe(32)
            await conn.execute("INSERT INTO app_devices (tenant_id, name, token_hash) VALUES (%s, %s, %s)",
                               (row["tenant_id"], row["name"], _hash(token)))
            await conn.execute(
                """UPDATE app_devices SET revoked_at = now(), push_token = NULL WHERE id IN (
                       SELECT id FROM app_devices WHERE tenant_id = %s AND revoked_at IS NULL
                        ORDER BY last_seen_at DESC, created_at DESC OFFSET %s)""", (row["tenant_id"], MAX_PHONES))
            await _refresh(conn, row["tenant_id"])
            shop = await (await conn.execute("SELECT name FROM tenants WHERE id = %s", (row["tenant_id"],))).fetchone()
    return {"status": "approved", "token": token, "name": shop["name"] if shop else ""}


async def _refresh(conn, tenant_id) -> None:
    """Keep the account's two flags in step with its phones."""
    await conn.execute(
        """UPDATE tenants SET
               app_linked = EXISTS (SELECT 1 FROM app_devices WHERE tenant_id = %(t)s AND revoked_at IS NULL),
               app_push = EXISTS (SELECT 1 FROM app_devices WHERE tenant_id = %(t)s AND revoked_at IS NULL AND push_token IS NOT NULL)
            WHERE id = %(t)s""", {"t": tenant_id})


VERSION = re.compile(r"\bSmara-Android/(\d{1,3}\.\d{1,3}\.\d{1,3})\b")


def app_version(user_agent: str | None) -> str | None:
    """The app's version from its User-Agent (Smara-Android/0.3.0); None for anything else."""
    found = VERSION.search(user_agent or "")
    return found.group(1) if found else None


async def phone_for_token(pool, token: str, version: str | None = None) -> dict | None:
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    async with pool.connection() as conn:
        return await (await conn.execute(
            """UPDATE app_devices SET last_seen_at = now(), app_version = coalesce(%s, app_version)
                WHERE token_hash = %s AND revoked_at IS NULL RETURNING id, tenant_id, name""", (version, _hash(token)))).fetchone()


async def voice_owner(pool, token: str) -> dict | None:
    """Who may use speech: a signed-in PC or a signed-in phone."""
    from src.bridge import approvals
    if token.startswith(TOKEN_PREFIX):
        return await phone_for_token(pool, token)
    return await approvals.owner_for_token(pool, token)


async def set_push(pool, phone: dict, push_token: str | None) -> None:
    async with pool.connection() as conn:
        if push_token:       # a phone belongs to one sign-in: an earlier one on the same phone stops being woken
            rows = await (await conn.execute(
                "UPDATE app_devices SET push_token = NULL WHERE push_token = %s AND id <> %s RETURNING tenant_id",
                (push_token, phone["id"]))).fetchall()
            for r in rows:
                await _refresh(conn, r["tenant_id"])
        await conn.execute("UPDATE app_devices SET push_token = %s WHERE id = %s", (push_token or None, phone["id"]))
        await _refresh(conn, phone["tenant_id"])


async def sign_out(pool, tenant_id, device_id=None) -> int:
    """One phone, or (device_id None) every phone of this account: a lost phone can be cut off from the chat."""
    async with pool.connection() as conn:
        cur = await conn.execute(
            """UPDATE app_devices SET revoked_at = now(), push_token = NULL
                WHERE tenant_id = %s AND revoked_at IS NULL AND (%s::uuid IS NULL OR id = %s::uuid)""", (tenant_id, device_id, device_id))
        await _refresh(conn, tenant_id)
        return cur.rowcount
