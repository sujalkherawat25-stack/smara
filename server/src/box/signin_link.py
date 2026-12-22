"""Sign in to a site yourself, in Smara's cloud browser, from your phone.

When a task needs the person signed in to a site (a login, an OTP, a CAPTCHA), the agent calls sign_in_link. The person
gets a one-time link: it shows a live picture of Smara's browser, phone-sized, and passes their taps and typing to it.
They sign in themselves and tap "Done": the browser's cookies are saved encrypted (saved_sites.py), the site is listed
under "signed-in sites", and the agent is told to carry on.

  - The agent never sees what is typed, nor the pictures; it is kept off the browser while the link is open.
  - The link works for LINK_MINUTES, only for that person's browser in that chat, and only on the phone that opened it first.
  - Nothing typed is stored or logged: it goes straight to the browser.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import logging
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from src import tenants
from src.box.saved_sites import SITE_DAYS, site_of
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
router = APIRouter()
LINK_MINUTES = 15
COOKIE = "smara_signin"


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


def _origin_ok(request: Request) -> bool:
    """Defense-in-depth CSRF check alongside SameSite=Strict cookie; reverse-proxy safe."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    parsed = urlparse(origin)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return False
    origin_host = parsed.netloc.lower()
    allowed = set()
    for hdr in ("x-forwarded-host", "host"):
        val = (request.headers.get(hdr) or "").split(",")[0].strip().lower()
        if val:
            allowed.add(val)
    pub = urlparse(getattr(request.app.state.settings, "public_base_url", "") or "").netloc.lower()
    if pub:
        allowed.add(pub)
    return origin_host in allowed


def _server(app):
    browsers = getattr(app.state, "browsers", None)
    return getattr(browsers, "server", browsers)


async def sign_in_link(app, ctx, args: dict) -> dict:
    """The agent's tool: send the person a link to sign in themselves on the page this chat's browser shows."""
    server = _server(app)
    if ctx.trust != "TRUSTED":
        return {"error": "only the person's own chat can send a sign-in link"}
    if (not server or not server.alive(ctx.id)) and not args.get("url"):
        return {"error": "no open page: give url (the site's sign-in page), or navigate there first"}
    if not getattr(server, "store", None):
        return {"error": "signing in through Smara's browser is not available on this server"}
    # A new link ends the person's earlier one first, so its browser is free to open the new site. 13 Dec 2026: the owner
    # asked for Google Calendar while a Luma link was open; the old link was ended only after, so the browser could not leave
    # Luma and a fresh Luma link went out three times, even after "skip luma".
    async with app.state.pool.connection() as conn:
        old = await (await conn.execute("UPDATE signin_links SET ended_at = now(), outcome = 'replaced' WHERE tenant_id = %s "
                                        "AND ended_at IS NULL RETURNING chat_id, site", (ctx.tenant_id,))).fetchall()
    for r in old:                               # an earlier link's browser is free again
        server.release(r["chat_id"])
    if args.get("url"):                         # the site's sign-in page, opened here so the link always shows that site
        out = await app.state.browsers.step(ctx.id, {"action": "navigate", "url": str(args["url"])}, tenant_id=ctx.tenant_id)
        if out.get("error"):
            return {"error": f"could not open {args['url']}: {out['error']}"}
    url = (server.page(ctx.id) or {}).get("url", "")
    site = site_of(url)
    if not site:
        return {"error": "the browser shows no site: navigate to the site's sign-in page first"}
    if not args.get("url") and old and any(r["site"] == site for r in old):
        return {"error": f"the browser still shows {site} from the earlier link, which has now ended. Give url = the sign-in page of "
                         "the site the person wants now."}
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    token = secrets.token_urlsafe(24)
    async with app.state.pool.connection() as conn:
        await conn.execute("INSERT INTO signin_links (tenant_id, token_hash, chat_id, site, expires_at) VALUES (%s, %s, %s, %s, %s)",
                           (ctx.tenant_id, _hash(token), ctx.id, site,
                            datetime.now(timezone.utc) + timedelta(minutes=LINK_MINUTES)))
    # The browser is not held yet: the agent may go on (another site, a web lookup) until the person taps Open on the link.
    link = f"{app.state.settings.public_base_url.rstrip('/')}/signin/{token}"
    why = " ".join(str(args.get("why", "")).split())[:200]
    text = (f"To carry on{(' (' + why + ')') if why else ''}, please sign in to {site} yourself:\n{link}\n\n"
            f"It opens Smara's browser on your phone. You type your details there; Smara does not see or keep them, only the "
            f"signed-in session (for {SITE_DAYS} days, or until you say 'sign out of {site}'). Tap Done when you are in. "
            f"The link works once, for {LINK_MINUTES} minutes.")
    await send_to_owner(app, tenant, text_message(tenant.owner_phone, text), kind="owner_text", requested=True)
    return {"sent": True, "site": site,
            "note": "The person has the link. Do not repeat it, and leave this site's page as it is; say nothing more about it "
                    "this turn. When they finish, you get a message and carry on from the signed-in page."}


async def _link(app, token: str, request: Request | None, claim: bool = False):
    """The open link for this token on this phone, or None. `claim` binds it to the phone that opens it first."""
    device = request.cookies.get(COOKIE, "") if request is not None else ""
    async with app.state.pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT * FROM signin_links WHERE token_hash = %s AND ended_at IS NULL AND expires_at > now()",
            (_hash(token),))).fetchone()
        if not row:
            return None, None
        if row["device_hash"] is None and claim:
            device = secrets.token_urlsafe(24)
            await conn.execute("UPDATE signin_links SET device_hash = %s, opened_at = now() WHERE id = %s AND device_hash IS NULL",
                               (_hash(device), row["id"]))
            return row, device
        if row["device_hash"] is None or not device or not secrets.compare_digest(row["device_hash"], _hash(device)):
            return None, None
    return row, None


async def _end(app, row, outcome: str) -> None:
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE signin_links SET ended_at = now(), outcome = %s WHERE id = %s", (outcome, row["id"]))
    server = _server(app)
    server.release(row["chat_id"])
    if server.alive(row["chat_id"]):
        await server.step(row["chat_id"], {"action": "person_view", "phone": False}, by_person=True)


async def _resume(app, row, text: str) -> None:
    """Tell the agent, as the person's next message in their chat, so it carries on."""
    from src.ingest.owner_flow import handle_owner
    from src.ingest.payload import InboundMessage
    tenant = await tenants.by_id(app.state.pool, str(row["tenant_id"]))
    if tenant is None:
        return
    msg = InboundMessage(wamid=f"signin-{row['id']}-{secrets.token_hex(4)}", sender=tenant.owner_phone, kind="text", text=text,
                         channel=tenant.owner_last_channel or "whatsapp", chat_id=getattr(tenant, "telegram_chat_id", None))
    try:
        await handle_owner(app, tenant, msg)
    except Exception:
        log.exception("could not carry on after a sign-in link")


def _later(app, coro) -> None:
    task = asyncio.create_task(coro)
    app.state.bg.add(task)
    task.add_done_callback(app.state.bg.discard)


GONE = ("<!DOCTYPE html><meta name=viewport content='width=device-width,initial-scale=1'><title>Smara sign-in</title>"
        "<body style='font:16px system-ui;margin:40px 20px'><h2>This link has ended</h2><p>It works once, on one phone, for "
        f"{LINK_MINUTES} minutes. Ask Smara in the chat for a new one.</p>")


async def _unclaimed(app, token: str):
    """The open link for this token if no phone has taken it yet."""
    async with app.state.pool.connection() as conn:
        return await (await conn.execute(
            "SELECT * FROM signin_links WHERE token_hash = %s AND ended_at IS NULL AND expires_at > now() AND device_hash IS NULL",
            (_hash(token),))).fetchone()


@router.get("/signin/{token}", response_class=HTMLResponse)
async def signin_page(token: str, request: Request):
    """Only shows the page. A visit does not take the link: chat apps and link scanners open links to make a preview, and
    would use it up before the person taps it. The person's tap on "Open" takes it (signin_open)."""
    app = request.app
    row, _ = await _link(app, token, request)
    start = row is None
    if start:
        row = await _unclaimed(app, token)
    if row is None:
        return HTMLResponse(GONE, status_code=410, headers=_NO_STORE)
    if not _server(app).alive(row["chat_id"]):
        return HTMLResponse(GONE.replace("This link has ended", "Smara's browser has closed"), status_code=410, headers=_NO_STORE)
    page = PAGE.replace("{SITE}", html.escape(str(row["site"]), quote=True)).replace("{START}", "true" if start else "false")
    return HTMLResponse(page, headers={**_NO_STORE, "X-Robots-Tag": "noindex, nofollow"})


@router.post("/signin/{token}/open")
async def signin_open(token: str, request: Request):
    """The person tapped Open: this phone takes the link (no other phone can use it after), and the browser turns phone-sized."""
    if not _origin_ok(request):
        return JSONResponse({"error": "origin"}, status_code=403)
    app = request.app
    row, device = await _link(app, token, request, claim=True)
    if row is None:
        return JSONResponse({"error": "ended"}, status_code=410)
    server = _server(app)
    if not server.alive(row["chat_id"]):
        return JSONResponse({"error": "closed"}, status_code=410)
    server.hold(row["chat_id"], LINK_MINUTES * 60 + 60)
    await server.step(row["chat_id"], {"action": "person_view", "phone": True}, by_person=True)
    resp = JSONResponse({"ok": True}, headers=_NO_STORE)
    if device:
        resp.set_cookie(COOKIE, device, max_age=LINK_MINUTES * 60 + 300, httponly=True, secure=True, samesite="strict")
    return resp


@router.get("/signin/{token}/shot")
async def signin_shot(token: str, request: Request):
    row, _ = await _link(request.app, token, request)
    if row is None:
        return Response(status_code=410)
    out = await _server(request.app).step(row["chat_id"], {"action": "person_shot"}, by_person=True)
    if not out.get("jpeg"):
        return Response(status_code=503)
    return Response(base64.b64decode(out["jpeg"]), media_type="image/jpeg", headers=_NO_STORE)


@router.post("/signin/{token}/act")
async def signin_act(token: str, request: Request):
    """A tap, typing, a key or a scroll from the person. Typed text goes straight to the browser and is never kept."""
    if not _origin_ok(request):
        return JSONResponse({"error": "origin"}, status_code=403)
    row, _ = await _link(request.app, token, request)
    if row is None:
        return JSONResponse({"error": "ended"}, status_code=410)
    body = await request.json()
    kind = str(body.get("do", ""))
    args = {"tap": lambda: {"action": "person_tap", "x": body.get("x"), "y": body.get("y")},
            "type": lambda: {"action": "person_type", "text": str(body.get("text", ""))[:500]},
            "key": lambda: {"action": "person_key", "value": str(body.get("key", ""))},
            "scroll": lambda: {"action": "person_scroll", "dy": body.get("dy", 0)}}.get(kind)
    if args is None:
        return JSONResponse({"error": "unknown"}, status_code=400)
    out = await _server(request.app).step(row["chat_id"], args(), by_person=True)
    return JSONResponse({"ok": bool(out.get("ok")), "error": out.get("error", "")})


@router.post("/signin/{token}/done")
async def signin_done(token: str, request: Request):
    if not _origin_ok(request):
        return JSONResponse({"error": "origin"}, status_code=403)
    app = request.app
    row, _ = await _link(app, token, request)
    if row is None:
        return JSONResponse({"error": "ended"}, status_code=410)
    server = _server(app)
    saved = await server.save_now(row["chat_id"], signed_in=row["site"])
    await _end(app, row, "done")
    if hasattr(app.state.browsers, "cleared"):
        app.state.browsers.cleared(row["chat_id"], row["site"])
    _later(app, _resume(app, row, f"[Signed in to {row['site']} through the sign-in link"
                                  f"{'' if saved else ' (the session could not be saved for later, only this chat has it)'}. "
                                  "Carry on with the task from the browser as it is now: read the page first.]"))
    return JSONResponse({"ok": True, "saved": saved})


@router.post("/signin/{token}/cancel")
async def signin_cancel(token: str, request: Request):
    if not _origin_ok(request):
        return JSONResponse({"error": "origin"}, status_code=403)
    app = request.app
    row, _ = await _link(app, token, request)
    if row is None:
        return JSONResponse({"error": "ended"}, status_code=410)
    server = _server(app)
    if server.alive(row["chat_id"]):            # whatever was typed or half-signed in on that site goes: nothing is saved
        await server.step(row["chat_id"], {"action": "forget_site", "site": row["site"]}, by_person=True)
    await _end(app, row, "cancelled")
    _later(app, _resume(app, row, f"[I chose not to sign in to {row['site']}. Do not ask again; carry on without it or tell me "
                                  "what you could not do.]"))
    return JSONResponse({"ok": True})


_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
             "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; style-src 'unsafe-inline'; "
                                        "script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"}

PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1"><title>Sign in to {SITE} - Smara</title>
<style>
:root{--bg:#f7f6f2;--ink:#1c1b19;--muted:#5f5a52;--line:#e1dbd0;--accent:#0b6b4f}
@media (prefers-color-scheme:dark){:root{--bg:#151412;--ink:#eeeae4;--muted:#a49d92;--line:#35312b;--accent:#5cc79f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.4 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{padding:10px 12px;border-bottom:1px solid var(--line)}h1{font-size:16px;margin:0}header p{margin:2px 0 0;color:var(--muted);font-size:13px}
#view{display:block;max-width:100%;max-height:calc(100vh - 270px);max-height:calc(100dvh - 270px);width:auto;height:auto;margin:0 auto;border:1px solid var(--line);touch-action:manipulation;background:#fff}
#start{max-width:430px;margin:24px auto;padding:0 16px}#start p{color:var(--muted)}body:not(.on) .live{display:none!important}body.on #start{display:none}
.bar{display:flex;gap:6px;padding:8px 10px;max-width:430px;margin:0 auto;flex-wrap:wrap}
input{flex:1;min-width:0;font:16px system-ui;padding:9px;border:1px solid var(--line);border-radius:8px;background:transparent;color:var(--ink)}
button{font:15px system-ui;padding:9px 12px;border-radius:8px;border:1px solid var(--line);background:transparent;color:var(--ink)}
button.main{background:var(--accent);border-color:var(--accent);color:#fff;flex:1}#msg{color:var(--muted);font-size:13px;padding:0 12px;max-width:430px;margin:0 auto}
</style></head><body>
<header><h1>Sign in to {SITE}</h1><p>Smara's browser, live. Tap a box on the picture, then type below. Smara does not see what you type.</p></header>
<div id="start"><p>Smara's browser is waiting on the {SITE} sign-in page. Tap Open to see it here and sign in yourself.
This link works on this phone only, once.</p><div class="bar"><button class="main" id="open">Open</button></div></div>
<img id="view" class="live" alt="The page in Smara's browser">
<div class="bar live"><input id="t" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="Tap a box above, then type here">
<button id="send">Type</button></div>
<div class="bar live"><button data-k="Enter">Enter</button><button data-k="Backspace">&#9003;</button><button data-k="Tab">Tab</button>
<button id="up">&#9650;</button><button id="down">&#9660;</button></div>
<div class="bar live"><button class="main" id="done">Done, I'm signed in</button><button id="cancel">Cancel</button></div>
<p id="msg"></p>
<script>
const base=location.pathname.replace(/\\/$/,''),img=document.getElementById('view'),msg=document.getElementById('msg');let live=true,busy=false;
function say(t){msg.textContent=t}
async function act(o){if(!live)return;busy=true;try{const r=await fetch(base+'/act',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(o)});
if(r.status==410){end('This link has ended.');return}const j=await r.json();if(j.error)say(j.error)}finally{busy=false;setTimeout(shot,250)}}
async function shot(){if(!live)return;try{const r=await fetch(base+'/shot',{cache:'no-store'});if(r.status==410){end('This link has ended.');return}
if(r.ok){const b=await r.blob(),u=URL.createObjectURL(b),old=img.src;img.src=u;if(old.startsWith('blob:'))URL.revokeObjectURL(old)}}catch(e){}}
function end(t){live=false;say(t);document.querySelectorAll('button,input').forEach(e=>e.disabled=true)}
img.addEventListener('click',e=>{const r=img.getBoundingClientRect();act({do:'tap',x:(e.clientX-r.left)/r.width,y:(e.clientY-r.top)/r.height})});
document.getElementById('send').onclick=()=>{const i=document.getElementById('t');if(!i.value)return;const v=i.value;i.value='';act({do:'type',text:v})};
document.getElementById('t').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();document.getElementById('send').click()}});
document.querySelectorAll('[data-k]').forEach(b=>b.onclick=()=>act({do:'key',key:b.dataset.k}));
document.getElementById('up').onclick=()=>act({do:'scroll',dy:-500});document.getElementById('down').onclick=()=>act({do:'scroll',dy:500});
document.getElementById('done').onclick=async()=>{const r=await fetch(base+'/done',{method:'POST'});end(r.ok?'Done. Smara is carrying on; you can go back to the chat.':'This link has ended.')};
document.getElementById('cancel').onclick=async()=>{await fetch(base+'/cancel',{method:'POST'});end('Cancelled. Nothing was saved.')};
function go(){document.body.classList.add('on');shot();setInterval(()=>{if(!busy)shot()},1200)}
document.getElementById('open').onclick=async()=>{const r=await fetch(base+'/open',{method:'POST'});if(r.ok)go();else end('This link has ended, or was opened on another phone. Ask Smara in the chat for a new one.')};
if(!{START})go();
</script></body></html>"""


# ---------------------------------------------------------------- chat commands (code, no model)

import re as _re  # noqa: E402

LIST = _re.compile(r"^\s*(signed[\s-]?in sites|my sign[\s-]?ins|my logins|saved (?:logins|sign[\s-]?ins)|logins|sign[\s-]?ins)\s*\??\s*$", _re.I)
OUT = _re.compile(r"^\s*(?:sign|log)[\s-]?out\s+(?:of\s+|from\s+)?(.+?)\s*(?:karo|kar do)?\s*[.!]?\s*$", _re.I)
EVERYWHERE = _re.compile(r"^(everywhere|all|all sites|every site|sab|sab jagah|everything)$", _re.I)
SITE_WORD = _re.compile(r"^[a-z0-9][a-z0-9.-]{1,60}$", _re.I)


def _days_left(saved_at: float) -> int:
    import time
    return max(0, SITE_DAYS - int((time.time() - float(saved_at)) // 86400))


async def command(app, tenant_id: str, text: str) -> str | None:
    """'signed-in sites', 'sign out of swiggy', 'sign out everywhere'. None when the message is not one of these."""
    server = _server(app)
    store = getattr(server, "store", None) if server else None
    if LIST.match(text or ""):
        if store is None:
            return "Smara's browser keeps no sign-ins on this server."
        sites = await store.sites(tenant_id)
        if not sites:
            return "You are not signed in to any site in Smara's browser."
        lines = [f"• {s} ({_days_left(i.get('saved_at', 0))} days left)" for s, i in sorted(sites.items())]
        return ("Signed in to, in Smara's browser:\n" + "\n".join(lines) +
                "\n\nSay 'sign out of <site>' to remove one, or 'sign out everywhere'.")
    m = OUT.match(text or "")
    if not m:
        return None
    what = m.group(1).strip().lower().rstrip(".")
    if store is None:
        return "Smara's browser keeps no sign-ins on this server."
    if EVERYWHERE.match(what):
        gone = await store.sign_out(tenant_id)
        await server.forget(tenant_id, gone)
        return ("Signed out of " + ", ".join(gone) + " in Smara's browser. Their saved sessions are deleted.") if gone else \
            "You were not signed in to any site in Smara's browser."
    if not SITE_WORD.match(what):
        return None
    site = site_of(what if "." in what else what + ".com")
    known = await store.sites(tenant_id)
    match = next((s for s in known if s == site or s.split(".")[0] == what.split(".")[0]), site)
    was = match in known
    gone = await store.sign_out(tenant_id, match)
    await server.forget(tenant_id, gone)
    if was:
        return f"Signed out of {match} in Smara's browser. Its saved session is deleted."
    return f"You were not signed in to {what} in Smara's browser; anything of it it had is now cleared."
