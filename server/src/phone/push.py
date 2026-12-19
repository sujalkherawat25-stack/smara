"""Wakes the phone through Firebase. The push says only "something is new": the words never pass through Google. The app then
reads them from Smara over its own connection. Off until FCM_SERVICE_ACCOUNT (the Firebase service account JSON, or the same in
base64) is set; without it the app still works and asks for news by itself.
"""
import base64
import json
import logging
import time

import httpx

log = logging.getLogger(__name__)
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
_token: dict = {"value": "", "until": 0.0, "for": ""}


def account(settings) -> dict | None:
    raw = (getattr(settings, "fcm_service_account", "") or "").strip()
    if not raw:
        return None
    try:
        got = json.loads(raw if raw.startswith("{") else base64.b64decode(raw))
        return got if got.get("project_id") and got.get("client_email") and got.get("private_key") else None
    except ValueError:
        log.warning("FCM_SERVICE_ACCOUNT is not readable JSON; phones are not woken")
        return None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _assertion(acc: dict, now: int) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": acc["client_email"], "scope": SCOPE, "aud": "https://oauth2.googleapis.com/token",
                            "iat": now, "exp": now + 3600}).encode())
    key = serialization.load_pem_private_key(acc["private_key"].encode(), password=None)
    return f"{head}.{body}." + _b64(key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256()))


async def _access(http: httpx.AsyncClient, acc: dict) -> str:
    if _token["for"] == acc["client_email"] and time.time() < _token["until"]:
        return _token["value"]
    r = await http.post("https://oauth2.googleapis.com/token", data={
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": _assertion(acc, int(time.time()))})
    r.raise_for_status()
    got = r.json()
    _token.update(value=got["access_token"], until=time.time() + int(got.get("expires_in", 3600)) - 120)
    _token["for"] = acc["client_email"]
    return got["access_token"]


async def wake(app, tenant_id: str, http: httpx.AsyncClient | None = None) -> int:
    """Tell this person's phones that something is new. Never raises: the message itself is already stored."""
    acc = account(getattr(app.state, "settings", None))
    if acc is None:
        return 0
    from src.phone import auth
    pool, own, sent = app.state.pool, http is None, 0
    http = http or httpx.AsyncClient(timeout=10, trust_env=False)
    try:
        async with pool.connection() as conn:
            phones = await (await conn.execute(
                "SELECT id, tenant_id, push_token FROM app_devices WHERE tenant_id = %s AND revoked_at IS NULL AND push_token IS NOT NULL",
                (tenant_id,))).fetchall()
        if not phones:
            return 0
        headers = {"Authorization": f"Bearer {await _access(http, acc)}"}
        for p in phones:
            r = await http.post(f"https://fcm.googleapis.com/v1/projects/{acc['project_id']}/messages:send", headers=headers,
                                json={"message": {"token": p["push_token"], "data": {"t": "new"}, "android": {"priority": "HIGH"}}})
            if r.status_code == 404 or (r.status_code == 400 and "registration token" in r.text):      # the app is gone from that phone
                await auth.set_push(pool, p, None)
            elif r.status_code >= 400:
                log.warning("a phone was not woken (HTTP %s)", r.status_code)
            else:
                sent += 1
    except Exception as err:
        log.warning("phones were not woken (%s)", type(err).__name__)
    finally:
        if own:
            await http.aclose()
    return sent
