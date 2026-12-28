"""Swiggy MCP connector: order food (Swiggy) and groceries (Instamart) from the chat, on the person's own Swiggy account,
with no PC.

  - The person connects once: a one-time link opens Swiggy's own sign-in, where they type their Swiggy number and the OTP
    Swiggy sends. Smara never sees either. Swiggy gives back a token, kept encrypted in the vault (secret "account_swiggy"); it
    renews itself (Swiggy rotates the renewal token, so the newest one is always the one kept) and lasts until the person says
    'disconnect swiggy' or Swiggy ends the session.
  - Looking around (addresses, restaurants, menus, products, orders) and filling the cart need no tap. Placing an order always
    does: the card is built from Swiggy's own cart (items, bill lines, total, exactly as Swiggy wrote them; address; Cash on
    Delivery), never from the model's words, and an order over Rs 1,000 is refused with the reason. Every message that shows
    Swiggy's results or an order says 'Powered by Swiggy' (or 'Powered by Instamart').
  - Swiggy's answers are for the order at hand only: they never go into Smara's long-term memory, the server log carries only a
    hashed account id, the tool, a correlation id, the time taken and the outcome, and the conversation's copies of Swiggy's
    answers (and what Smara said with them in the conversation log) are wiped once the chat has been quiet for KEEP_HOURS, at
    once when an order is turned down or not placed, and on 'disconnect swiggy'.

Talks MCP (JSON-RPC over streamable HTTP, stateless JSON) to {SWIGGY_BASE_URL}/food and /im, signed in with OAuth 2.1 + PKCE
and dynamic client registration, as Swiggy's MCP docs describe: placing an order is never retried blindly (orders are
checked first, and an unclear answer is never followed by a second order by itself); 429 waits for Retry-After; tracking is
asked at most every 10 s; a person waits at most RETRY_BUDGET_S for retries; servers are initialised one after another.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import itertools
import json
import logging
import random
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from src import tenants, vault
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter()

PROVIDER = "swiggy"
SECRET = "account_swiggy"
SCOPE = "mcp:tools"
LINK_MINUTES = 15
CAP_RUPEES = 1000                 # Swiggy's v1 limit for one order placed through Smara
RETRY_BUDGET_S = 30               # the longest a person waits for retries
TRACK_EVERY_S = 10                # Swiggy: tracking no more often than this
KEEP_HOURS = 2                    # Swiggy's answers in a conversation are wiped this long after it goes quiet
ORDER_CHECK_WAIT_S = 3            # after an unclear answer to an order, wait this long before looking at the orders
PROTOCOL = "2025-06-18"
SERVERS = {"food": "/food", "instamart": "/im"}
BRAND = {"food": "Powered by Swiggy", "instamart": "Powered by Instamart"}
TOOL_SERVICE = {"swiggy_food": "food", "swiggy_instamart": "instamart"}
TOOLS = frozenset(TOOL_SERVICE)
PAY_CASH = "Cash"

TRANSPORT: httpx.AsyncBaseTransport | None = None       # tests put a fake Swiggy here
_sleep = asyncio.sleep                                    # and a clock that does not wait
_IDS = itertools.count(1)
_META: dict[str, dict] = {}                               # base url -> Swiggy's sign-in addresses
_LOCKS: dict[str, asyncio.Lock] = {}                      # tenant -> one renewal at a time (renewal tokens rotate)
_READY: dict[tuple[str, str], float] = {}                 # (tenant, server) -> when the MCP session was initialised
_TRACKED: dict[tuple[str, str], tuple[float, dict]] = {}  # (tenant, service) -> last tracking answer
_SCHEMAS: dict[tuple[str, str], dict] = {}                # (base, tool) -> Swiggy's input schema, read when a call was refused
STATS = {"calls": 0, "failed": 0, "refreshes": 0, "orders_placed": 0, "orders_unclear": 0}


class NotConnected(Exception):
    def __init__(self, revoked: bool = False):
        super().__init__("swiggy not connected")
        self.revoked = revoked


class SwiggyError(Exception):
    """kind: auth (401) | revoked (419) | busy (429) | server (5xx, internal, no answer) | input (400) | forbidden | domain
    (Swiggy answered and said no: closed, out of stock, ...). reached is False when the request certainly never got to
    Swiggy (no connection, or the handshake before it failed), so an order in it cannot have been placed."""

    def __init__(self, message: str, *, kind: str = "server", status: int = 0, retry_after: float | None = None,
                 reached: bool = True):
        super().__init__(message)
        self.kind, self.status, self.retry_after, self.reached = kind, status, retry_after, reached


def configured(app) -> bool:
    s = app.state.settings
    return bool(getattr(s, "swiggy_base_url", "") and s.public_base_url)


def _base(app) -> str:
    return app.state.settings.swiggy_base_url.rstrip("/")


def redirect_uri(app) -> str:
    return app.state.settings.public_base_url.rstrip("/") + "/account/swiggy/callback"


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _web(timeout: float = 20) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=timeout)


def _lock(tenant_id: str) -> asyncio.Lock:
    return _LOCKS.setdefault(tenant_id, asyncio.Lock())


async def saved(pool, tenant_id: str) -> dict | None:
    try:
        raw = await vault.get_secret(pool, tenant_id, SECRET)
    except Exception as e:
        log.warning("swiggy connection could not be read: %s", type(e).__name__)
        return None
    return json.loads(raw) if raw else None


async def linked(app, tenant_id: str) -> bool:
    """Swiggy is set up on this server and this person has connected it (no decryption: the secret's name is enough)."""
    if not configured(app):
        return False
    try:
        async with app.state.pool.connection() as conn:
            row = await (await conn.execute("SELECT 1 FROM tenant_secrets WHERE tenant_id = %s AND name = %s",
                                            (tenant_id, SECRET))).fetchone()
    except Exception:
        return False
    return row is not None


# ---------------------------------------------------------------- Swiggy's sign-in addresses and Smara's client

def _same_site(url: str, base: str) -> bool:
    """A sign-in address Swiggy's discovery document gives must be https and on Swiggy's own domain."""
    u, b = urlparse(url), urlparse(base)
    tail = lambda h: ".".join((h or "").lower().split(".")[-2:])
    return u.scheme == "https" and bool(u.hostname) and tail(u.hostname) == tail(b.hostname)


async def _endpoints(app) -> dict:
    base = _base(app)
    if base in _META:
        return _META[base]
    eps = {"issuer": base, "authorization_endpoint": base + "/auth/authorize", "token_endpoint": base + "/auth/token",
           "registration_endpoint": base + "/auth/register", "logout_endpoint": base + "/auth/logout"}
    try:
        async with _web(10) as web:
            r = await web.get(base + "/.well-known/oauth-authorization-server")
        meta = r.json() if r.status_code == 200 else {}
        for k in ("authorization_endpoint", "token_endpoint", "registration_endpoint", "issuer"):
            if isinstance(meta.get(k), str) and _same_site(meta[k], base):
                eps[k] = meta[k].rstrip("/") if k == "issuer" else meta[k]
    except Exception as e:
        log.info("swiggy discovery unavailable (%s): using the documented addresses", type(e).__name__)
    _META[base] = eps
    return eps


async def _client(app) -> dict:
    """Smara's OAuth client at Swiggy, registered once (dynamic client registration) for this server and return address."""
    eps, redirect = await _endpoints(app), redirect_uri(app)
    key = (PROVIDER, eps["issuer"], redirect)
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute("SELECT client_id, secret_sealed FROM oauth_clients WHERE provider = %s AND issuer = %s "
                                        "AND redirect_uri = %s", key)).fetchone()
    if row is None:
        async with _web(15) as web:
            r = await web.post(eps["registration_endpoint"], json={
                "client_name": "Smara", "redirect_uris": [redirect], "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE})
        if r.status_code not in (200, 201) or not (r.json() or {}).get("client_id"):
            raise SwiggyError(f"Swiggy did not register Smara (HTTP {r.status_code})", status=r.status_code)
        got = r.json()
        sealed = vault.seal("swiggy_client", str(got["client_secret"]).encode()) if got.get("client_secret") else None
        async with app.state.pool.connection() as conn:
            await conn.execute("INSERT INTO oauth_clients (provider, issuer, redirect_uri, client_id, secret_sealed) VALUES "
                               "(%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", (*key, str(got["client_id"]), sealed))
            row = await (await conn.execute("SELECT client_id, secret_sealed FROM oauth_clients WHERE provider = %s AND "
                                            "issuer = %s AND redirect_uri = %s", key)).fetchone()   # whoever won the race
    secret = vault.unseal("swiggy_client", row["secret_sealed"]).decode() if row["secret_sealed"] else ""
    return {"client_id": row["client_id"], "client_secret": secret}


# ---------------------------------------------------------------- the agent's tool: send the "connect Swiggy" link

async def connect_account(app, ctx, args: dict) -> dict:
    if ctx.trust != "TRUSTED":
        return {"error": "only the person's own chat can connect their accounts"}
    if not configured(app):
        return {"error": "Ordering from Swiggy in the chat is not switched on yet. Tell the person plainly; if their PC is paired, "
                         "the order can be placed there (run_on_pc)."}
    if await saved(app.state.pool, ctx.tenant_id):
        return {"already_connected": True, "note": "Swiggy is connected: use swiggy_food or swiggy_instamart now."}
    token, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE connect_links SET ended_at = now(), outcome = 'replaced' WHERE tenant_id = %s AND provider = %s "
                           "AND ended_at IS NULL", (ctx.tenant_id, PROVIDER))
        await conn.execute("INSERT INTO connect_links (tenant_id, provider, token_hash, chat_id, scopes, verifier, expires_at) "
                           "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                           (ctx.tenant_id, PROVIDER, _hash(token), ctx.id, [SCOPE], verifier,
                            datetime.now(timezone.utc) + timedelta(minutes=LINK_MINUTES)))
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    link = f"{app.state.settings.public_base_url.rstrip('/')}/account/connect/{token}"
    why = " ".join(str(args.get("why", "")).split())[:160]
    text = (f"{('To ' + why + ', c') if why else 'C'}onnect your Swiggy account:\n{link}\n\n"
            "It opens Swiggy's own sign-in: type your Swiggy number and the OTP Swiggy sends you. Smara never sees them. Then you "
            f"can order food (Swiggy) and groceries (Instamart) right here: Cash on Delivery, up to Rs {CAP_RUPEES:,} an order, and "
            "nothing is ordered until you tap Approve. Say 'disconnect swiggy' any time. "
            f"The link works for {LINK_MINUTES} minutes.")
    await send_to_owner(app, tenant, text_message(tenant.owner_phone, text), kind="owner_text", requested=True)
    return {"sent": True, "note": "The person has the link. Say nothing more about it this turn and do not repeat the link; "
                                  "you get a message when they have connected, then carry on with the order."}


async def authorize(app, row, token: str):
    """The link was opened: on to Swiggy's sign-in (called by /account/connect/{token} for a Swiggy link). A visit uses
    nothing up (link previews are harmless): only Swiggy's answer does."""
    from src.accounts.google import _page, _HEADERS
    if not configured(app):
        return _page("This link has ended", "Ask Smara in the chat for a new one.", 410)
    try:
        client, eps = await _client(app), await _endpoints(app)
    except Exception as e:
        log.warning("swiggy sign-in could not start: %s", type(e).__name__)
        return _page("That did not work", "Swiggy could not be reached just now. Ask Smara in the chat for a new link.", 502)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(row["verifier"].encode()).digest()).rstrip(b"=").decode()
    params = {"response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect_uri(app),
              "code_challenge": challenge, "code_challenge_method": "S256", "state": token, "scope": SCOPE}
    return RedirectResponse(eps["authorization_endpoint"] + "?" + urlencode(params), status_code=302, headers=_HEADERS)


async def _store(app, tenant_id: str, tok: dict, before: dict | None = None) -> dict:
    before = before or {}
    data = {"access_token": tok["access_token"], "refresh_token": tok.get("refresh_token") or before.get("refresh_token", ""),
            "expires_at": time.time() + float(tok.get("expires_in") or 3600),
            "connected_at": before.get("connected_at") or time.time()}
    await vault.put_secret(app.state.pool, tenant_id, SECRET, json.dumps(data))
    return data


@router.get("/account/swiggy/callback", response_class=HTMLResponse)
async def swiggy_callback(request: Request):
    from src.accounts.google import _end, _later, _open_link, _page, _resume
    app = request.app
    q = request.query_params
    row = await _open_link(app.state.pool, q.get("state", "")) if q.get("state") else None
    if row is None or row["provider"] != PROVIDER:
        return _page("This link has ended", "Ask Smara in the chat for a new one.", 410)
    if q.get("error") or not q.get("code"):
        if await _end(app.state.pool, row, "declined"):
            _later(app, _resume(app, row, "[I did not connect my Swiggy account. Do not ask again now; tell me what you could not "
                                          "do, or do it another way.]"))
        return _page("Not connected", "Nothing was shared with Smara. You can go back to the chat.")
    try:
        client, eps = await _client(app), await _endpoints(app)
        body = {"grant_type": "authorization_code", "code": q["code"], "code_verifier": row["verifier"],
                "redirect_uri": redirect_uri(app), "client_id": client["client_id"]}
        if client["client_secret"]:
            body["client_secret"] = client["client_secret"]
        async with _web(20) as web:
            r = await web.post(eps["token_endpoint"], json=body)
        r.raise_for_status()
        tok = r.json()
        if not tok.get("access_token"):
            raise ValueError("no access token")
    except Exception as e:
        log.warning("swiggy sign-in could not be finished: %s", type(e).__name__)
        return _page("That did not work", "Swiggy did not finish the sign-in. Ask Smara in the chat for a new link.", 502)
    if not await _end(app.state.pool, row, "done"):
        return _page("Already done", "You can go back to the chat.")
    tenant_id = str(row["tenant_id"])
    await _store(app, tenant_id, tok)
    _forget_memory(tenant_id)
    _later(app, _resume(app, row, "[Connected my Swiggy account. Carry on with what I asked: use swiggy_food or swiggy_instamart.]"))
    return _page("Connected", "Smara can now order from Swiggy and Instamart for you, Cash on Delivery. Nothing is ordered until you "
                              "tap Approve in the chat. You can go back to the chat. Powered by Swiggy.")


# ---------------------------------------------------------------- tokens

async def _token(app, tenant_id: str, stale: str = "") -> str:
    """A live access token: the saved one, or a renewed one when it is about to end (or Swiggy refused `stale`)."""
    async with _lock(tenant_id):
        data = await saved(app.state.pool, tenant_id)
        if not data or not data.get("access_token"):
            raise NotConnected()
        if stale and data["access_token"] != stale:
            return data["access_token"]                    # another call renewed it meanwhile
        if not stale and float(data.get("expires_at") or 0) - 60 > time.time():
            return data["access_token"]
        return await _refresh(app, tenant_id, data)


async def _refresh(app, tenant_id: str, data: dict) -> str:
    if not data.get("refresh_token"):
        await _drop_token(app, tenant_id)
        raise NotConnected()
    eps, started = await _endpoints(app), time.monotonic()
    body = {"grant_type": "refresh_token", "refresh_token": data["refresh_token"]}
    for attempt in range(4):
        try:
            async with _web(15) as web:
                r = await web.post(eps["token_endpoint"], json=body)        # JSON, no Authorization header (Swiggy's docs)
        except httpx.TransportError:
            r = None
        if r is not None and r.status_code < 500:
            break
        wait = 0.5 * 2 ** attempt * (1 + random.random() * 0.3)
        if attempt == 3 or time.monotonic() - started + wait > RETRY_BUDGET_S:
            raise SwiggyError("Swiggy's sign-in did not answer", kind="server", status=r.status_code if r is not None else 0)
        await _sleep(wait)
    if r.status_code in (400, 401, 403, 419):           # renewal refused (ended, revoked, replaced): connect again
        await _drop_token(app, tenant_id)
        raise NotConnected(revoked=r.status_code == 419)
    if r.status_code >= 300:
        raise SwiggyError(f"Swiggy's sign-in answered {r.status_code}", status=r.status_code)
    tok = r.json()
    if not tok.get("access_token"):
        raise SwiggyError("Swiggy's sign-in gave no token")
    await _store(app, tenant_id, tok, data)             # the new renewal token replaces the old one at once (they rotate)
    STATS["refreshes"] += 1
    return tok["access_token"]


async def _drop_token(app, tenant_id: str) -> None:
    await vault.delete_secret(app.state.pool, tenant_id, SECRET)
    _forget_memory(tenant_id)


def _forget_memory(tenant_id: str) -> None:
    for d in (_READY, _TRACKED):
        for k in [k for k in d if k[0] == tenant_id]:
            d.pop(k, None)


# ---------------------------------------------------------------- MCP over HTTP

def _retry_after(r: httpx.Response) -> float:
    try:
        return max(0.0, float(r.headers.get("retry-after", "")))
    except ValueError:
        return 30.0


def _body(r: httpx.Response) -> dict:
    """The JSON-RPC answer: plain JSON, or (should Swiggy stream) the last data line of an event stream."""
    text = r.text or ""
    if "text/event-stream" in r.headers.get("content-type", ""):
        lines = [ln[5:].strip() for ln in text.splitlines() if ln.startswith("data:")]
        text = lines[-1] if lines else ""
    try:
        out = json.loads(text) if text.strip() else {}
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


async def _rpc(app, server: str, method: str, params: dict | None, token: str, notify: bool = False) -> dict:
    url = _base(app) + SERVERS[server]
    msg = {"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {})}
    if not notify:
        msg["id"] = next(_IDS)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
               "Content-Type": "application/json", "MCP-Protocol-Version": PROTOCOL}
    try:
        async with _web(40) as web:
            r = await web.post(url, json=msg, headers=headers)
    except httpx.TransportError as e:
        raise SwiggyError(f"Swiggy did not answer ({type(e).__name__})", kind="server",
                          reached=not isinstance(e, httpx.ConnectError)) from None
    if r.status_code == 401:
        raise SwiggyError("signed out", kind="auth", status=401)
    if r.status_code == 419:
        raise SwiggyError("Swiggy ended this sign-in", kind="revoked", status=419)
    if r.status_code == 429:
        raise SwiggyError("Swiggy is busy", kind="busy", status=429, retry_after=_retry_after(r))
    if r.status_code >= 500:
        raise SwiggyError(f"Swiggy had a problem (HTTP {r.status_code})", kind="server", status=r.status_code)
    body = _body(r)
    if r.status_code == 403:
        raise SwiggyError("Swiggy did not allow that", kind="forbidden", status=403)
    if r.status_code >= 400:
        err = body.get("error") if isinstance(body.get("error"), dict) else {}
        raise SwiggyError(str(err.get("message") or f"Swiggy refused the request (HTTP {r.status_code})")[:300], kind="input",
                          status=r.status_code)
    if notify:
        return {}
    if isinstance(body.get("error"), dict):
        code, text = body["error"].get("code"), str(body["error"].get("message") or "Swiggy refused the request")[:300]
        kind = {-32001: "auth", -32000: "busy", -32003: "forbidden", -32603: "server"}.get(code, "input")
        raise SwiggyError(text, kind=kind, status=r.status_code, retry_after=_retry_after(r) if kind == "busy" else None)
    return body.get("result") if isinstance(body.get("result"), dict) else {}


async def _ready(app, tenant_id: str, server: str, token: str) -> None:
    """The MCP handshake, once an hour per person and server, never per call."""
    key = (tenant_id, server)
    done = _READY.get(key)
    if done is not None and time.monotonic() - done < 3600:      # (a missing entry is never "ready": the clock may be young)
        return
    await _rpc(app, server, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                          "clientInfo": {"name": "Smara", "version": "1"}}, token)
    await _rpc(app, server, "notifications/initialized", None, token, notify=True)
    _READY[key] = time.monotonic()


def unwrap(result: dict) -> dict:
    """A tool's answer: structuredContent, or the JSON in its first text block. Swiggy saying no (isError, success: false)
    becomes a SwiggyError of kind 'domain' with Swiggy's own message."""
    content = result.get("structuredContent") if isinstance(result, dict) else None
    if content is None:
        for block in (result.get("content") or []) if isinstance(result, dict) else []:
            if isinstance(block, dict) and block.get("type") == "text":
                try:
                    content = json.loads(block.get("text") or "")
                except ValueError:
                    content = {"text": str(block.get("text") or "")[:4000]}
                break
    failed = isinstance(result, dict) and result.get("isError") is True
    if isinstance(content, dict) and content.get("success") is False:
        failed = True
    if failed:
        err = content.get("error") if isinstance(content, dict) else None
        text = (err.get("message") if isinstance(err, dict) else err if isinstance(err, str) else None) or \
            (content.get("message") if isinstance(content, dict) else None) or \
            (content.get("text") if isinstance(content, dict) else None) or "Swiggy could not do that"
        raise SwiggyError(str(text)[:300], kind="domain")
    return content if isinstance(content, dict) else {"data": content}


def _log(cid: str, tenant_id: str, tool: str, started: float, outcome: str) -> None:
    """What the server log keeps of a Swiggy call: never a body, an address, an order or a Swiggy user id."""
    log.info("swiggy call cid=%s user=sha256:%s tool=%s ms=%d outcome=%s", cid, _hash(tenant_id)[:16], tool,
             (time.monotonic() - started) * 1000, outcome)


async def call(app, tenant_id: str, server: str, tool: str, arguments: dict, *, place: bool = False) -> dict:
    """One Swiggy tool call. A refused token is renewed once; 429 waits for Retry-After and a hiccup is tried again with
    backoff, within RETRY_BUDGET_S. An order (place=True) is never tried again here: an unclear answer goes back to the caller,
    which looks at the orders first."""
    started, attempt, renewed = time.monotonic(), 0, False
    cid = secrets.token_hex(6)
    STATS["calls"] += 1
    token = await _token(app, tenant_id)
    while True:
        try:
            try:
                await _ready(app, tenant_id, server, token)
            except SwiggyError as e:
                e.reached = False                          # the handshake failed: the call itself was never sent
                raise
            out = unwrap(await _rpc(app, server, "tools/call", {"name": tool, "arguments": arguments}, token))
            _log(cid, tenant_id, tool, started, "ok")
            return out
        except SwiggyError as e:
            if e.kind == "auth" and not renewed:           # an expired token: renew once and ask again (the call never ran)
                renewed = True
                _READY.pop((tenant_id, server), None)
                token = await _token(app, tenant_id, stale=token)
                continue
            _log(cid, tenant_id, tool, started, e.kind)
            if e.kind in ("auth", "revoked"):
                STATS["failed"] += 1
                await _drop_token(app, tenant_id)
                raise NotConnected(revoked=e.kind == "revoked") from None
            wait = e.retry_after if e.kind == "busy" else 0.5 * 2 ** attempt * (1 + random.random() * 0.3) if e.kind == "server" else None
            if place or wait is None or attempt >= 3 or time.monotonic() - started + wait > RETRY_BUDGET_S:
                STATS["failed"] += 1
                raise
            attempt += 1
            await _sleep(wait)


async def _schema(app, tenant_id: str, server: str, tool: str) -> dict | None:
    """Swiggy's own description of what a tool takes, read from tools/list (only after Swiggy refused our arguments)."""
    key = (_base(app), tool)
    if key not in _SCHEMAS:
        try:
            token = await _token(app, tenant_id)
            await _ready(app, tenant_id, server, token)
            listed = await _rpc(app, server, "tools/list", {}, token)
            for t in listed.get("tools") or []:
                if isinstance(t, dict) and t.get("name"):
                    _SCHEMAS[(_base(app), t["name"])] = t.get("inputSchema") or {}
        except Exception:
            return None
    return _SCHEMAS.get(key)


# ---------------------------------------------------------------- what the model sees

DROP = re.compile(r"(phone|mobile|email|latitude|longitude|^lat$|^lng$|coordinates?|rider|delivery_?partner|deliveryInfo|mapInfo|"
                  r"upiIntentUrl|bridgeUrl|paasId|transactionId|userId|user_id|customer|markdown|image|imageId|cloudinary|icon|"
                  r"^html$|widget|_meta)", re.I)


def clean(v, depth: int = 0, items: int = 12):
    """Swiggy's answer as the model sees it: no phone numbers, coordinates, delivery-partner details, payment links or
    pictures; long lists cut to `items`."""
    if depth > 8:
        return None
    if isinstance(v, dict):
        return {k: clean(x, depth + 1, items) for k, x in v.items() if not DROP.search(str(k)) and x not in (None, "", [], {})}
    if isinstance(v, list):
        out = [clean(x, depth + 1, items) for x in v[:items]]
        return out + [f"... {len(v) - items} more"] if len(v) > items else out
    if isinstance(v, str):
        return v[:400]
    return v


def find(v, *keys, depth: int = 0):
    """The first value under any of `keys`, anywhere in Swiggy's answer (its shapes nest data under data.data)."""
    if depth > 6:
        return None
    if isinstance(v, dict):
        for k in keys:
            if k in v and v[k] not in (None, ""):
                return v[k]
        for x in v.values():
            got = find(x, *keys, depth=depth + 1)
            if got is not None:
                return got
    elif isinstance(v, list):
        for x in v:
            got = find(x, *keys, depth=depth + 1)
            if got is not None:
                return got
    return None


def rupees(v) -> float | None:
    """'₹ 1,249.50', 'Rs 412', 412, {'value': 412} -> 412.0."""
    if isinstance(v, dict):
        v = find(v, "value", "amount", "total")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v or ""))
    return float(m.group(0).replace(",", "")) if m else None


def shown(v) -> str | None:
    """A price exactly as Swiggy sent it: its own text ('₹ 74'), or its number after the rupee sign, never rounded."""
    if isinstance(v, dict):
        v = find(v, "displayValue", "display_value", "value", "amount", "total")
    if v is None or v == "" or isinstance(v, (bool, dict, list)):
        return None
    if isinstance(v, (int, float)):
        return f"₹{v}"
    return " ".join(str(v).split())[:40]


def only_open(out: dict) -> dict:
    """Restaurants Swiggy says are not OPEN are taken out: they are never offered."""
    hidden = 0

    def walk(v):
        nonlocal hidden
        if isinstance(v, dict):
            for k, x in list(v.items()):
                if k == "restaurants" and isinstance(x, list):
                    keep = [r for r in x if not isinstance(r, dict) or str(r.get("availabilityStatus", "OPEN")).upper() == "OPEN"]
                    hidden += len(x) - len(keep)
                    v[k] = keep
                else:
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    walk(out)
    if hidden:
        out["closed_hidden"] = f"{hidden} closed or unavailable restaurant(s) left out: never offer those"
    return out


# ---------------------------------------------------------------- the agent's tools

def _arg(args: dict, *names):
    for n in names:
        if args.get(n) not in (None, "", []):
            return args[n]
    return None


ACTIONS = {
    "food": {"addresses": "get_addresses", "search_restaurants": "search_restaurants", "search_menu": "search_menu",
             "menu": "get_restaurant_menu", "cart": "get_food_cart", "update_cart": "update_food_cart", "clear_cart": "flush_food_cart",
             "orders": "get_food_orders", "track": "track_food_order", "order_details": "get_food_order_details",
             "place_order": "place_food_order"},
    "instamart": {"addresses": "get_addresses", "search": "search_products", "go_to_items": "your_go_to_items", "cart": "get_cart",
                  "update_cart": "update_cart", "clear_cart": "clear_cart", "orders": "get_orders", "track": "get_delivery_status",
                  "place_order": "checkout"},
}
NEEDS_ADDRESS = {"food": {"search_restaurants", "search_menu", "menu", "cart", "update_cart", "orders"},
                 "instamart": {"search", "go_to_items", "update_cart", "track"}}


async def _addresses(app, tenant_id: str, service: str) -> tuple[list[dict], dict]:
    """The person's saved Swiggy addresses (up to 3 pages) and Swiggy's own pick among them."""
    found, resolution = [], {}
    for page in (1, 2, 3):
        out = await call(app, tenant_id, service, "get_addresses", {"page": page})
        found += [a for a in (find(out, "addresses") or []) if isinstance(a, dict) and a.get("id")]
        resolution = resolution or (find(out, "resolution") or {})
        if not (find(out, "pagination") or {}).get("hasMore"):
            break
    return found, resolution if isinstance(resolution, dict) else {}


def address_label(a: dict) -> str:
    tag = str(a.get("addressTag") or a.get("addressCategory") or "").strip()
    line = " ".join(str(a.get("addressLine") or "").split())
    line = line if len(line) <= 70 else line[:67] + "..."
    return f"{tag}: {line}" if tag and line else tag or line or "saved address"


async def _address_id(app, tenant_id: str, service: str, args: dict) -> tuple[str | None, dict | None]:
    """The address to use: the one given, or Swiggy's own clear pick. Otherwise a question for the person."""
    given = _arg(args, "address_id", "addressId")
    if given:
        return str(given), None
    found, res = await _addresses(app, tenant_id, service)
    if not found:
        return None, {"error": "There is no saved delivery address on this Swiggy account. The person adds one in the Swiggy app "
                               "first (Smara does not add addresses)."}
    pick = res.get("defaultAddressId") if not res.get("needsUserClarification") else None
    if len(found) == 1:
        pick = found[0]["id"]
    if pick:
        return str(pick), None
    return None, {"question": "Which address should Swiggy deliver to?", "addresses": [{"address_id": a["id"], "label": address_label(a)}
                                                                                      for a in found[:10]],
                  "next": "Ask the person which one (by its label), then call again with address_id."}


async def _note_session(app, ctx) -> None:
    """This conversation now holds Swiggy's answers: they are wiped once it has been quiet for KEEP_HOURS. `since` (the first
    use) and `used_at` (the latest) bound what Smara said with them in the conversation log."""
    try:
        async with app.state.pool.connection() as conn:
            await conn.execute("INSERT INTO swiggy_sessions (session_id, tenant_id) VALUES (%s, %s) ON CONFLICT (session_id) "
                               "DO UPDATE SET used_at = now()", (str(ctx.id), ctx.tenant_id))
    except Exception:
        log.warning("swiggy: could not note the conversation for clean-up", exc_info=True)


def _not_connected(service: str, revoked: bool = False) -> dict:
    why = "Swiggy ended the sign-in" if revoked else "Swiggy is not connected (or its sign-in has ended)"
    return {"error": f"{why}. Call connect_account with provider swiggy to send the person the link; they connect once.",
            "needs": "connect_account"}


async def food(app, ctx, args: dict) -> dict:
    return await _run(app, ctx, "food", args)


async def instamart(app, ctx, args: dict) -> dict:
    return await _run(app, ctx, "instamart", args)


async def _run(app, ctx, service: str, args: dict) -> dict:
    action = str(args.get("action") or "")
    if ctx.trust != "TRUSTED":
        return {"error": "only the person's own chat can use their Swiggy account"}
    if not configured(app):
        return {"error": "Ordering from Swiggy in the chat is not switched on on this server."}
    if action not in ACTIONS[service]:
        return {"error": f"action must be one of: {', '.join(ACTIONS[service])}"}
    if action == "place_order":
        return {"error": "placing an order needs the person's tap on a card; call this again with action place_order and address_id"}
    await _note_session(app, ctx)
    tool = ACTIONS[service][action]
    try:
        address = None
        if action in NEEDS_ADDRESS[service]:
            address, ask = await _address_id(app, ctx.tenant_id, service, args)
            if ask:
                return ask
        params = _params(service, action, args, address)
        if isinstance(params, str):
            return {"error": params}
        if action == "track":
            hit = _TRACKED.get((ctx.tenant_id, service))
            if hit and time.monotonic() - hit[0] < TRACK_EVERY_S:
                return {**hit[1], "note": f"Checked {int(time.monotonic() - hit[0])} s ago; Swiggy asks not to check more often "
                                          f"than every {TRACK_EVERY_S} seconds. Tell the person this status."}
        if action == "addresses":
            found, res = await _addresses(app, ctx.tenant_id, service)
            out = {"addresses": [{"address_id": a["id"], "label": address_label(a)} for a in found[:10]],
                   "swiggy_suggests": res.get("defaultAddressId") if not res.get("needsUserClarification") else None}
        else:
            out = clean(await call(app, ctx.tenant_id, service, tool, params))
        if action == "search_restaurants":
            out = only_open(out)
        if action in ("update_cart", "cart") and service == "food":
            out["next"] = "One restaurant per cart: adding from another restaurant replaces the whole cart, so ask first."
        if action == "track":
            _TRACKED[(ctx.tenant_id, service)] = (time.monotonic(), out)
        out["show"] = f"{BRAND[service]}. Give prices, charges, times and offers exactly as written here: never rounded or reworded."
        return out
    except NotConnected as e:
        return _not_connected(service, e.revoked)
    except SwiggyError as e:
        out = {"error": f"Swiggy: {e}"}
        if e.kind == "busy":
            out["error"] = f"Swiggy is busy right now; try again in {int(e.retry_after or 30)} seconds."
        elif e.kind == "input" and (schema := await _schema(app, ctx.tenant_id, service, tool)):
            out["swiggy_expects"] = schema
        elif e.kind == "domain":
            out["note"] = "This is Swiggy's own answer (closed, out of stock, not deliverable...): tell the person; do not repeat it."
        return out


def _params(service: str, action: str, args: dict, address: str | None) -> dict | str:
    """Our plain arguments in Swiggy's own names (Swiggy's MCP tool docs, read 28 Dec 2026)."""
    q, offset = _arg(args, "query"), _arg(args, "offset")
    if service == "food":
        if action in ("search_restaurants", "search_menu"):
            if not q:
                return "give query (what to look for)"
            p = {"query": str(q)[:100], "addressId": address}
            if offset is not None:
                p["offset"] = int(offset)
            if action == "search_menu":
                if _arg(args, "restaurant_id"):
                    p["restaurantIdOfAddedItem"] = str(args["restaurant_id"])
                if args.get("veg_only"):
                    p["vegFilter"] = 1
            return p
        if action == "menu":
            if not _arg(args, "restaurant_id"):
                return "give restaurant_id (from search_restaurants or search_menu)"
            return {"restaurantId": str(args["restaurant_id"]), "addressId": address, "page": int(_arg(args, "page") or 1)}
        if action == "cart":
            return {"addressId": address}
        if action == "update_cart":
            items = args.get("items")
            if not _arg(args, "restaurant_id") or not isinstance(items, list) or not items:
                return "give restaurant_id and items (the whole cart you want, from search_menu or menu)"
            p = {"restaurantId": str(args["restaurant_id"]), "cartItems": items, "addressId": address}
            if _arg(args, "restaurant_name"):
                p["restaurantName"] = str(args["restaurant_name"])[:100]
            return p
        if action == "clear_cart":
            return {}
        if action == "orders":
            return {"addressId": address, "activeOnly": bool(args.get("active_only")), "orderCount": 5}
        if action in ("track", "order_details"):
            if action == "order_details" and not _arg(args, "order_id"):
                return "give order_id (from orders)"
            return {"orderId": str(args["order_id"])} if _arg(args, "order_id") else {}
        return {}
    if action == "search":
        if not q:
            return "give query (what to look for)"
        return {"query": str(q)[:100], "addressId": address, **({"offset": int(offset)} if offset is not None else {})}
    if action == "go_to_items":
        return {"addressId": address, **({"offset": int(offset)} if offset is not None else {})}
    if action == "update_cart":
        items = args.get("items")
        if not isinstance(items, list) or not items:
            return "give items: the whole cart you want, each {spinId, skuId, quantity} from search"
        return {"items": items, "selectedAddressId": address}
    if action == "orders":
        return {"count": 10, "activeOnly": bool(args.get("active_only"))}
    if action == "track":
        if not _arg(args, "order_id"):
            return "give order_id (from orders)"
        return {"orderId": str(args["order_id"]), "addressId": address}
    return {}


# ---------------------------------------------------------------- placing an order: one card, one try

def _items(cart) -> list[dict]:
    rows = []
    for it in find(cart, "items") or []:
        if not isinstance(it, dict):
            continue
        name = it.get("name") or it.get("itemName") or it.get("item_name") or it.get("displayName") or "item"
        qty = it.get("quantity") or it.get("qty") or 1
        raw = (it.get("final_price") or it.get("total") or it.get("discountedFinalPrice") or it.get("subtotal")
               or it.get("price") or it.get("offerPrice"))
        rows.append({"name": " ".join(str(name).split())[:60], "qty": int(rupees(qty) or 1), "price": rupees(raw),
                     "shown": shown(raw)})
    return rows


TOTAL_KEYS = ("to_pay", "toPay", "grand_total", "cartTotalAmount", "totalAmount")


def _total(cart) -> tuple[float | None, str | None]:
    """What the person pays, fees and taxes included ('to pay' wherever it sits, before any other total): as a number for
    the limit, and exactly as Swiggy wrote it for the person."""
    for key in TOTAL_KEYS:
        raw = find(cart, key)
        if (found := rupees(raw)) is not None:
            return found, shown(raw)
    return None, None


def cart_total(cart) -> float | None:
    return _total(cart)[0]


BILL_KEYS = ("billBreakup", "bill_breakup", "billDetails", "bill_details", "billItems", "priceBreakup", "price_breakup",
             "charges", "fees")
LABEL_KEYS = ("label", "title", "name", "displayName", "display_name", "text")
VALUE_KEYS = ("displayValue", "display_value", "value", "amount", "price", "total")


def bill_lines(cart) -> list[str]:
    """Swiggy's own bill lines (item total, fees, taxes, offers), label and amount exactly as Swiggy wrote them. Only lists
    of labelled amounts: a bare field name is never shown as if it were Swiggy's wording."""
    rows, out = find(cart, *BILL_KEYS), []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        label = next((r[k] for k in LABEL_KEYS if isinstance(r.get(k), str) and r[k].strip()), None)
        value = next((shown(r[k]) for k in VALUE_KEYS if shown(r.get(k)) is not None), None)
        if label and value:
            out.append(f"{' '.join(label.split())[:50]}: {value}")
    return out[:10]


def _cash_ok(cart) -> bool:
    """Cash on Delivery is on offer for this cart (when Swiggy lists the ways to pay)."""
    methods = find(cart, "availablePaymentMethods")
    if not isinstance(methods, list) or not methods:
        return True                                    # not listed: Swiggy itself refuses the order if cash is not possible
    return any(re.search(r"\bcash\b|\bcod\b|cash.?on.?delivery", json.dumps(m).lower()) for m in methods)


def _fingerprint(service: str, address: str, items: list[dict], total: float) -> str:
    return _hash(json.dumps([service, address, sorted((i["name"], i["qty"], i["price"], i["shown"] or "") for i in items), total],
                            default=str))


async def _cart(app, tenant_id: str, service: str, address: str) -> dict:
    return await call(app, tenant_id, service, "get_food_cart" if service == "food" else "get_cart",
                      {"addressId": address} if service == "food" else {})


async def _recent(pool, tenant_id: str, service: str, minutes: int) -> list[dict]:
    async with pool.connection() as conn:
        return await (await conn.execute(
            "SELECT id, cart_hash, outcome, created_at FROM swiggy_order_attempts WHERE tenant_id = %s AND service = %s AND "
            "created_at > now() - make_interval(mins => %s) ORDER BY created_at DESC", (tenant_id, service, minutes))).fetchall()


async def _active_orders(app, tenant_id: str, service: str, address: str) -> list[dict]:
    if service == "food":
        out = await call(app, tenant_id, service, "get_food_orders", {"addressId": address, "activeOnly": True, "orderCount": 5})
    else:
        out = await call(app, tenant_id, service, "get_orders", {"count": 10, "activeOnly": True})
    return [o for o in (find(out, "orders") or []) if isinstance(o, dict)]


async def prepare_order(app, ctx, name: str, args: dict) -> str | None:
    """Before the card: the address is one of theirs, the cart is Swiggy's own, it is within Rs 1,000, Cash on Delivery is
    possible, and no earlier try may already be an order. Fills args['_order'] (what the card shows and what is placed);
    anything the model sent there is overwritten. Returns an error for the model, or None."""
    service = TOOL_SERVICE[name]
    args.pop("_order", None)
    if not configured(app):
        return "Ordering from Swiggy in the chat is not switched on on this server."
    await _note_session(app, ctx)                     # the card and its pending call hold Swiggy's cart: cleaned up later
    try:
        found, _ = await _addresses(app, ctx.tenant_id, service)
        address = str(_arg(args, "address_id", "addressId") or "")
        chosen = next((a for a in found if str(a["id"]) == address), None)
        if chosen is None:
            return ("give address_id: one of the person's saved Swiggy addresses (action addresses), the one they chose. "
                    "Ask them if it is not clear.")
        cart = await _cart(app, ctx.tenant_id, service, address)
        items, (total, total_shown) = _items(cart), _total(cart)
        if not items:
            return "The Swiggy cart is empty: fill it first (update_cart), then show it to the person."
        if total is None:
            return "Swiggy's cart did not show a total to pay, so it cannot be approved. Show the cart (action cart) and try again."
        if total > CAP_RUPEES:
            return (f"This order comes to {total_shown} and orders through Smara are limited to Rs {CAP_RUPEES:,} each. Tell the "
                    "person plainly; take something out (update_cart) to bring it under the limit, or they can order it in the "
                    "Swiggy app.")
        if not _cash_ok(cart):
            return ("Swiggy does not offer Cash on Delivery for this order, and Smara orders only with Cash on Delivery. Tell the "
                    "person; they can order it in the Swiggy app.")
        unserviceable = find(cart, "unserviceableItems")
        if isinstance(unserviceable, list) and unserviceable:
            return "Some items in the Instamart cart cannot be delivered to this address: take them out (update_cart) first."
        if service == "food" and (find(cart, "isOpen") is False or str(find(cart, "availabilityStatus") or "OPEN").upper() != "OPEN"):
            return "The restaurant is not open now, so it cannot take the order. Tell the person and offer an open one."
        fingerprint = _fingerprint(service, address, items, total)
        recent = await _recent(app.state.pool, ctx.tenant_id, service, 60)
        if any(r["outcome"] == "placed" and r["cart_hash"] == fingerprint and
               r["created_at"] > datetime.now(timezone.utc) - timedelta(minutes=15) for r in recent):
            return "This exact order was already placed a few minutes ago. Do not order it again unless the person clearly asks for a second one."
        unclear = [r for r in recent if r["outcome"] in ("unknown", "placing")]
        if unclear and args.get("checked_swiggy_app"):           # they looked: it is not there, so that try is over
            await _forget_attempts(app.state.pool, ctx.tenant_id, service, "unknown")
        elif unclear:
            active = await _active_orders(app, ctx.tenant_id, service, address)
            if active:
                return ("An earlier order may already have gone through: Swiggy shows an active order. Do not order again. Tell the "
                        "person and show it (action orders).")
            return ("An earlier order got no clear answer from Swiggy, and it may still have gone through. Ask the person to look in "
                    "the Swiggy app (Orders) first. Only if they say it is not there, call place_order again with "
                    "checked_swiggy_app=true.")
    except NotConnected as e:
        return _not_connected(service, e.revoked)["error"]
    except SwiggyError as e:
        return f"Swiggy: {e}" if e.kind != "busy" else f"Swiggy is busy right now; try again in {int(e.retry_after or 30)} seconds."
    note = " ".join(str(_arg(args, "note") or "").split())[:120] if service == "food" else ""
    args["_order"] = {"service": service, "address_id": address, "address": address_label(chosen), "items": items[:25],
                      "more_items": max(0, len(items) - 25), "total": total, "total_shown": total_shown,
                      "bill": bill_lines(cart), "fingerprint": fingerprint, "note": note,
                      "restaurant": " ".join(str(find(cart, "restaurant_name", "restaurantName") or "").split())[:60] if service == "food" else "",
                      "warned": bool(unclear)}
    return None


def card_text(order: dict | None) -> str:
    """The one card before an order: Swiggy's own items, bill lines and total exactly as Swiggy wrote them, the address,
    Cash on Delivery."""
    if not isinstance(order, dict):
        return "Place this Swiggy order?"
    service = order.get("service", "food")
    head = "Place this Swiggy order?" if service == "food" else "Place this Instamart order?"
    lines = [head, ""]
    if order.get("warned"):
        lines += ["Your last order got no clear answer from Swiggy. Check the Swiggy app first so you do not get it twice.", ""]
    if order.get("restaurant"):
        lines.append(order["restaurant"])
    for it in order.get("items") or []:
        price = f"  {it['shown']}" if it.get("shown") else ""
        lines.append(f"{it['qty']} x {it['name']}{price}")
    if order.get("more_items"):
        lines.append(f"... and {order['more_items']} more")
    if order.get("bill"):
        lines += [""] + list(order["bill"])
    lines += ["", f"Total to pay: {order.get('total_shown') or shown(order.get('total'))}", "Payment: Cash on Delivery",
              f"Deliver to: {order.get('address', '')}"]
    if order.get("note"):
        lines.append(f"Note to the restaurant: {order['note']}")
    lines += ["", BRAND.get(service, BRAND["food"])]
    return "\n".join(lines)


async def _attempt(pool, tenant_id: str, service: str, fingerprint: str) -> int | None:
    """Writes down the try before it is made. None when another try for this service is being made right now."""
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"swiggy:{tenant_id}:{service}",))
            busy = await (await conn.execute(
                "SELECT 1 FROM swiggy_order_attempts WHERE tenant_id = %s AND service = %s AND outcome = 'placing' AND "
                "created_at > now() - interval '5 minutes'", (tenant_id, service))).fetchone()
            if busy:
                return None
            row = await (await conn.execute(
                "INSERT INTO swiggy_order_attempts (tenant_id, service, cart_hash, outcome) VALUES (%s, %s, %s, 'placing') RETURNING id",
                (tenant_id, service, fingerprint))).fetchone()
    return row["id"]


async def _outcome(pool, attempt_id: int, outcome: str) -> None:
    """placed or unknown are kept (a short while, as a fingerprint) so nothing is ordered twice; a try that ordered nothing
    is deleted: nothing is kept from an order that did not happen."""
    async with pool.connection() as conn:
        if outcome == "not_placed":
            await conn.execute("DELETE FROM swiggy_order_attempts WHERE id = %s", (attempt_id,))
        else:
            await conn.execute("UPDATE swiggy_order_attempts SET outcome = %s, updated_at = now() WHERE id = %s", (outcome, attempt_id))


async def _forget_attempts(pool, tenant_id: str, service: str, outcome: str) -> None:
    async with pool.connection() as conn:
        await conn.execute("DELETE FROM swiggy_order_attempts WHERE tenant_id = %s AND service = %s AND outcome = %s",
                           (tenant_id, service, outcome))


async def place_approved(app, ctx, name: str, args: dict) -> dict:
    """The person tapped Approve: place exactly the order the card showed, once. Swiggy's cart is read again first, so a
    changed cart is never ordered on an old approval."""
    service, order = TOOL_SERVICE[name], args.get("_order")
    if not isinstance(order, dict) or order.get("service") != service:
        return {"error": "Nothing was ordered: the request lost its details. Show the cart again and ask the person."}
    pool, tenant_id = app.state.pool, ctx.tenant_id
    await _note_session(app, ctx)
    try:
        cart = await _cart(app, tenant_id, service, order["address_id"])
        items, total = _items(cart), cart_total(cart)
        if total is None or _fingerprint(service, order["address_id"], items, total) != order["fingerprint"]:
            return {"ordered": False, "error": "Nothing was ordered: the Swiggy cart changed after the card was shown. Show the "
                                               "new cart and ask again (one new card)."}
        if total > CAP_RUPEES:
            return {"ordered": False, "error": f"Nothing was ordered: it is over the Rs {CAP_RUPEES:,} limit."}
    except NotConnected as e:
        return {"ordered": False, **_not_connected(service, e.revoked)}
    except SwiggyError as e:
        return {"ordered": False, "error": f"Nothing was ordered: Swiggy could not show the cart ({e}). Try again in a minute."}
    attempt = await _attempt(pool, tenant_id, service, order["fingerprint"])
    if attempt is None:
        return {"ordered": False, "error": "An order is being placed right now; wait for its answer. Nothing more was ordered."}
    tool = ACTIONS[service]["place_order"]
    params = {"addressId": order["address_id"], "paymentMethod": PAY_CASH}
    if service == "food" and order.get("note"):
        params["noteToRestaurant"] = order["note"]
    try:
        out = await call(app, tenant_id, service, tool, params, place=True)
    except NotConnected as e:
        await _outcome(pool, attempt, "not_placed")
        return {"ordered": False, **_not_connected(service, e.revoked)}
    except SwiggyError as e:
        if e.kind != "server" or not e.reached:       # Swiggy turned it down, or never got it (busy, refused, unreachable)
            await _outcome(pool, attempt, "not_placed")
            reason = (f"Swiggy is busy; try again in {int(e.retry_after or 30)} seconds" if e.kind == "busy" else
                      "Swiggy could not be reached; try again in a minute" if not e.reached else str(e))
            return {"ordered": False, "error": f"Nothing was ordered: {reason}.",
                    "note": "Tell the person Swiggy's reason in plain words."}
        return await _unclear(app, ctx, service, order, attempt)       # no clear answer: look, never try again by itself
    status = str(find(out, "status", "orderStatus") or "").upper()
    if "PENDING" in status:                           # not a cash order after all: never call it ordered
        await _outcome(pool, attempt, "unknown")
        STATS["orders_unclear"] += 1
        return {"ordered": "unclear", "note": "Swiggy is waiting for a payment, which Smara never makes. Tell the person to open "
                                              "the Swiggy app (Orders) to finish or cancel it. Do not order again."}
    await _outcome(pool, attempt, "placed")
    await _forget_attempts(pool, tenant_id, service, "unknown")            # an earlier unclear try is settled by this order
    STATS["orders_placed"] += 1
    total = shown(find(out, "totalAmount", "cartTotal", "orderTotal")) or order.get("total_shown")
    return {"ordered": True, "order_id": find(out, "orderId", "order_id"), "status": status or "PLACED", "total_to_pay": total,
            "payment": "Cash on Delivery", "orders": [clean(o) for o in (find(out, "orders") or [])][:5],
            "note": f"Tell the person it is ordered, the total exactly as given and Cash on Delivery, and that they can ask you "
                    f"to track it. To cancel they use the Swiggy app. {BRAND[service]}."}


async def _unclear(app, ctx, service: str, order: dict, attempt: int) -> dict:
    """Swiggy gave no clear answer to the order (an error on its side, or no answer at all). It may still have gone through, so
    it is never placed again by itself: the orders are looked at once, after a short wait."""
    await _sleep(ORDER_CHECK_WAIT_S)
    try:
        active = await _active_orders(app, ctx.tenant_id, service, order["address_id"])
    except Exception:
        active = []
    match = [o for o in active if abs((rupees(find(o, "orderTotal", "totalAmount")) or -1) - order["total"]) < 1]
    if match:
        await _outcome(app.state.pool, attempt, "placed")
        STATS["orders_placed"] += 1
        return {"ordered": True, "order_id": find(match[0], "orderId"), "total_to_pay": order.get("total_shown"), "payment": "Cash on Delivery",
                "note": f"Swiggy answered unclearly but the order is in their list: tell the person it is ordered. {BRAND[service]}."}
    await _outcome(app.state.pool, attempt, "unknown")
    STATS["orders_unclear"] += 1
    return {"ordered": "unclear", "note": "Swiggy did not answer clearly and the order is not in their list yet. It may still go "
                                          "through. Nothing will be tried again by itself. Tell the person to check the Swiggy app "
                                          "(Orders) in a minute, and not to order again until they have."}


# ---------------------------------------------------------------- Swiggy's data out of memory, logs and old chats

def used_in_turn(messages: list[dict]) -> bool:
    """The latest turn (since the person's last message) called a Swiggy tool."""
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user" and not str(m.get("content") or "").startswith("[system note]")),
               default=-1)
    return any(c.get("function", {}).get("name") in TOOLS for m in messages[last + 1:] for c in (m.get("tool_calls") or []))


REMOVED = json.dumps({"removed": "Swiggy's answer is no longer kept. Ask Swiggy again (the same action) if it is needed."})
CHAT_REMOVED = "(Swiggy order details removed)"


def _services_shown(messages: list[dict]) -> list[str]:
    """The Swiggy services whose answers (not just errors) reached the model in the latest turn."""
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user" and not str(m.get("content") or "").startswith("[system note]")),
               default=-1)
    names = {c.get("id"): c.get("function", {}).get("name") for m in messages[last + 1:] for c in (m.get("tool_calls") or [])}
    used = []
    for m in messages[last + 1:]:
        name = names.get(m.get("tool_call_id")) if m.get("role") == "tool" else None
        if name not in TOOLS or TOOL_SERVICE[name] in used:
            continue
        try:
            out = json.loads(m.get("content") or "{}")
        except ValueError:
            out = {}                                    # cut short: it held Swiggy's answer
        if not isinstance(out, dict) or "error" not in out or "ordered" in out:
            used.append(TOOL_SERVICE[name])
    return used


def brand_footer(messages: list[dict], text: str) -> str:
    """'Powered by Swiggy' / 'Powered by Instamart' under any message that shows Swiggy's results or an order, when the
    model did not already write it."""
    lines = [BRAND[s] for s in _services_shown(messages) if BRAND[s].lower() not in (text or "").lower()]
    return "\n\n" + "\n".join(lines) if lines and (text or "").strip() else ""


def order_failed(messages: list[dict]) -> bool:
    """The latest turn's order was turned down by the person or not placed: nothing of it is kept."""
    last = max((i for i, m in enumerate(messages) if m.get("role") == "user" and not str(m.get("content") or "").startswith("[system note]")),
               default=-1)
    ids = set()
    for m in messages[last + 1:]:
        for c in m.get("tool_calls") or []:
            fn = c.get("function") or {}
            if fn.get("name") in TOOLS and '"place_order"' in (fn.get("arguments") or ""):
                ids.add(c.get("id"))
    for m in messages[last + 1:]:
        if m.get("role") == "tool" and m.get("tool_call_id") in ids:
            try:
                out = json.loads(m.get("content") or "{}")
            except ValueError:
                continue
            if isinstance(out, dict) and (out.get("ordered") is False or out.get("error") == "the owner rejected this action"):
                return True
    return False


async def note_reply(app, session_id: str) -> None:
    """What Smara just said in this conversation (its reply, or an order card) came from Swiggy's answers."""
    try:
        async with app.state.pool.connection() as conn:
            await conn.execute("UPDATE swiggy_sessions SET used_at = now() WHERE session_id = %s", (str(session_id),))
    except Exception:
        log.warning("swiggy: could not note the reply for clean-up", exc_info=True)


async def turn_ended(app, session_id: str, messages: list[dict]) -> None:
    """After a turn that used Swiggy (its reply is sent): the reply is noted for clean-up, and if the order was turned down
    or not placed, Swiggy's answers leave the conversation and its log now, not hours later."""
    await note_reply(app, session_id)
    if order_failed(messages):
        try:
            await forget_conversations(app, session_id=str(session_id), quiet_hours=0)
        except Exception:
            log.warning("swiggy: could not clear a failed order's details now; the regular pass will", exc_info=True)


def scrub(messages: list[dict]) -> tuple[list[dict], int]:
    """The conversation without Swiggy's answers: each Swiggy tool result becomes a short note, its arguments keep only the
    action, and what Smara said after it in that turn (it repeats Swiggy's items, prices, address) is blanked. The person's
    own words and every other turn are left exactly as they were."""
    ids, out, n, in_turn = set(), [], 0, False
    for m in messages:
        if m.get("role") == "user" and not str(m.get("content") or "").startswith("[system note]"):
            in_turn = False
        if m.get("role") == "assistant" and in_turn and m.get("content") and m.get("content") != CHAT_REMOVED:
            m, n = {**m, "content": CHAT_REMOVED}, n + 1
        if m.get("role") == "assistant" and m.get("tool_calls"):
            calls = []
            for c in m["tool_calls"]:
                fn = c.get("function") or {}
                if fn.get("name") in TOOLS:
                    in_turn = True
                    ids.add(c.get("id"))
                    try:
                        action = json.loads(fn.get("arguments") or "{}").get("action", "")
                    except (ValueError, AttributeError):
                        action = ""
                    c = {**c, "function": {**fn, "arguments": json.dumps({"action": action})}}
                calls.append(c)
            m = {**m, "tool_calls": calls}
        elif m.get("role") == "tool" and m.get("tool_call_id") in ids and m.get("content") != REMOVED:
            m, n = {**m, "content": REMOVED}, n + 1
        out.append(m)
    return out, n


async def forget_conversations(app, tenant_id: str | None = None, quiet_hours: float = KEEP_HOURS,
                               session_id: str | None = None) -> int:
    """Wipe Swiggy's answers from conversations that used Swiggy: those quiet for `quiet_hours` (the scheduler), every one of
    a person's (tenant_id, quiet_hours=0: on 'disconnect swiggy'), or one (session_id: an order that did not happen). What
    Smara said with them (replies, order cards) is blanked in the conversation log too, and the copy kept to resend a refused
    WhatsApp reply is dropped. A conversation running right now is left for the next pass."""
    done, where, params = 0, ["used_at < now() - make_interval(secs => %s)"], [quiet_hours * 3600]
    if tenant_id:
        where, params = where + ["tenant_id = %s"], params + [tenant_id]
    if session_id:
        where, params = where + ["session_id = %s"], params + [session_id]
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            f"SELECT session_id, tenant_id, since, used_at FROM swiggy_sessions WHERE {' AND '.join(where)} LIMIT 200",
            params)).fetchall()
    for r in rows:
        async with app.state.pool.connection() as conn:
            async with conn.transaction():
                s = await (await conn.execute("SELECT messages, status, pending FROM agent_sessions WHERE id::text = %s FOR UPDATE",
                                              (r["session_id"],))).fetchone()
                if s is not None and s["status"] == "RUNNING":
                    continue
                if s is not None:
                    cleaned, n = scrub(s["messages"] or [])
                    if n:
                        await conn.execute("UPDATE agent_sessions SET messages = %s WHERE id::text = %s",
                                           (json.dumps(cleaned), r["session_id"]))
                    if s["status"] == "WAITING_APPROVAL" and (s["pending"] or {}).get("name") in TOOLS:
                        # an order card nobody tapped: it holds Swiggy's cart, and a food order hours later is not what
                        # they approved, so it ends (a late tap is answered 'already handled')
                        await conn.execute("UPDATE agent_sessions SET status = 'DONE', pending = NULL WHERE id::text = %s",
                                           (r["session_id"],))
                window = (r["tenant_id"], r["since"], r["used_at"])
                await conn.execute(
                    "UPDATE chat_messages SET content = %s WHERE tenant_id = %s AND role = 'smara' AND session_id::text = %s "
                    "AND created_at >= %s AND created_at <= %s + interval '2 minutes' AND content <> %s",
                    (CHAT_REMOVED, r["tenant_id"], r["session_id"], r["since"], r["used_at"], CHAT_REMOVED))
                await conn.execute(
                    "UPDATE outbound_messages SET payload = NULL WHERE tenant_id = %s AND created_at >= %s "
                    "AND created_at <= %s + interval '2 minutes' AND kind IN ('owner_text', 'owner_note') AND status <> 'held' "
                    "AND payload IS NOT NULL", window)
                await conn.execute("DELETE FROM swiggy_sessions WHERE session_id = %s", (r["session_id"],))
                done += 1
    return done


_LAST_PASS: list[float | None] = [None]       # when the last pass ran (None: not yet)


async def clean_up(app, now=None) -> None:
    """The scheduler's pass, every 10 minutes: quiet conversations' Swiggy answers, and order fingerprints past KEEP_HOURS."""
    if _LAST_PASS[0] is not None and time.monotonic() - _LAST_PASS[0] < 600:
        return
    _LAST_PASS[0] = time.monotonic()
    await forget_conversations(app)
    async with app.state.pool.connection() as conn:
        await conn.execute("DELETE FROM swiggy_order_attempts WHERE created_at < now() - make_interval(secs => %s)",
                           (KEEP_HOURS * 3600,))


# ---------------------------------------------------------------- chat commands (code, no model)

DISCONNECT = re.compile(r"^\s*(disconnect|remove|unlink)\s+(swiggy|instamart)( account)?\s*[.!]?\s*$", re.I)


async def disconnect(app, tenant_id: str) -> dict:
    """'disconnect swiggy': Swiggy's session is ended, the token, the order notes and every copy of Swiggy's answers in the
    person's conversations are deleted."""
    data = await saved(app.state.pool, tenant_id)
    if data and configured(app):
        try:
            eps = await _endpoints(app)
            async with _web(10) as web:
                await web.post(eps["logout_endpoint"], headers={"Authorization": f"Bearer {data.get('access_token', '')}"})
        except Exception:
            log.info("swiggy logout did not answer; the saved token is deleted anyway")
    await _drop_token(app, tenant_id)
    async with app.state.pool.connection() as conn:
        await conn.execute("DELETE FROM swiggy_order_attempts WHERE tenant_id = %s", (tenant_id,))
        await conn.execute("DELETE FROM connect_links WHERE tenant_id = %s AND provider = %s", (tenant_id, PROVIDER))
    wiped = await forget_conversations(app, tenant_id, quiet_hours=0)
    return {"was_connected": bool(data), "conversations_cleaned": wiped}


async def command(app, tenant_id: str, text: str) -> str | None:
    if not DISCONNECT.match(text or ""):
        return None
    done = await disconnect(app, tenant_id)
    if not done["was_connected"]:
        return "Your Swiggy account is not connected."
    return ("Disconnected Swiggy. Smara can no longer order for you, and what it had from Swiggy is deleted. "
            "Ask me to connect Swiggy again any time.")
