"""Sign in with a one-time code from the chat: Smara fills in the person's number or email on a site, the site sends them a
code, they reply with it, and the code goes straight into the page.

  - The agent never sees the code: it is typed into the box the agent clicked, by code, and is not written to the chat log.
  - After it, the browser's sign-in is saved encrypted (saved_sites.py), so the next time no code is needed.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time

from src import tenants
from src.box.saved_sites import site_of
from src.loop.owner_channel import send_to_owner
from src.loop.whatsapp import text_message

log = logging.getLogger(__name__)
FRESH_S = 10 * 60
CODE = re.compile(r"^\s*(?:code|otp)?\s*(?:is|hai|:)?\s*([0-9]{4,8}|(?=[A-Za-z]*[0-9])[A-Za-z0-9]{6})\s*\.?\s*$", re.I)


def _asks(app) -> dict:
    if not hasattr(app.state, "code_asks"):
        app.state.code_asks = {}
    return app.state.code_asks


def _server(app):
    browsers = getattr(app.state, "browsers", None)
    return getattr(browsers, "server", browsers)


async def ask_for_code(app, ctx, args: dict) -> dict:
    """The agent's tool: the site's code box is open and clicked; ask the person for the code the site just sent them."""
    if ctx.trust != "TRUSTED":
        return {"error": "only the person's own chat can ask them for a sign-in code"}
    server = _server(app)
    if not server or not server.alive(ctx.id):
        return {"error": "no open page: fill in their number or email on the site's sign-in page first"}
    site = site_of((server.page(ctx.id) or {}).get("url", ""))
    if not site:
        return {"error": "the browser shows no site"}
    sent_to = " ".join(str(args.get("sent_to", "")).split())[:60]
    _asks(app)[ctx.tenant_id] = {"sid": ctx.id, "site": site, "at": time.time()}
    tenant = await tenants.by_id(app.state.pool, ctx.tenant_id)
    text = (f"{site} has sent a one-time code{(' to ' + sent_to) if sent_to else ''}. Reply here with just the code: Smara types "
            f"it into {site} itself and does not keep it. After this you stay signed in, so no code next time.")
    await send_to_owner(app, tenant, text_message(tenant.owner_phone, text), kind="owner_text", requested=True)
    return {"asked": True, "site": site,
            "note": "STOP now and say nothing more. When they reply, the code is typed into the box you clicked (you never see "
                    "it) and you get a message to carry on: then read the page and press the site's verify/continue button if "
                    "it did not go on by itself."}


async def capture(app, tenant_id: str, text: str) -> str | None:
    """The person's reply is the code a site asked for: typed into that page, never logged or shown to the agent."""
    ask = _asks(app).get(tenant_id)
    m = CODE.match(text or "")
    if not ask or not m or time.time() - ask["at"] > FRESH_S:
        return None
    server = _server(app)
    if not server or not server.alive(ask["sid"]):
        _asks(app).pop(tenant_id, None)
        return "Smara's browser for that sign-in has closed. Ask again and I'll start the sign-in afresh."
    _asks(app).pop(tenant_id, None)
    out = await server.step(ask["sid"], {"action": "person_type", "text": m.group(1)}, by_person=True)
    if out.get("error"):
        return f"I could not type the code into {ask['site']}. Ask me to try the sign-in again."
    from src.box.signin_link import _later
    _later(app, _after_code(app, tenant_id, ask))
    return f"Typing the code into {ask['site']}…"


async def _after_code(app, tenant_id: str, ask: dict) -> None:
    await asyncio.sleep(4)                         # the site signs in: then its session is saved for next time
    server = _server(app)
    try:
        await server.save_now(ask["sid"], signed_in=ask["site"])
    except Exception as e:
        log.warning("sign-in after a code could not be saved: %s", type(e).__name__)
    from src.box.signin_link import _resume
    await _resume(app, {"tenant_id": tenant_id, "id": f"code-{ask['site']}", "chat_id": ask["sid"]},
                  f"[I replied with the code for {ask['site']}; it was typed into the box you clicked. Read the page now and carry on "
                  "(press the verify or continue button if it is still there).]")
