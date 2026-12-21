"""Admin commands in Telegram, for the people who run Smara (ADMIN_TELEGRAM_IDS; if unset, the ops chat OPS_TELEGRAM_CHAT_ID).

An admin invites people from the chat, without a server login:
    /invite                       a one-use code (20 hours) and its link, to forward to anyone (or tap "New invite link" in /admin)
    /invite 6765688446 Ramesh     the same, and the bot sends the link to that Telegram user itself
                                  (works for anyone who has written to the bot, e.g. someone on the waitlist)
    /waitlist                     who asked for access, each with a one-tap Approve (WhatsApp) or Invite (Telegram) button
    /approve 9000000001           approve a WhatsApp waitlist request: the account is made at once (same as admin WhatsApp)
    /limit 9000000001 [2x 30d]    see or raise someone's daily limit
    /invites                      codes that can still be used
    /revoke SMA-AB12              switch a code off
    /admin                        this list
Anyone else who types these gets the normal behaviour (a stranger lands on the waitlist), so nothing here is reachable by them.
"""
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx

from src.ingest.onboarding import new_code
from src.loop.wa_format import to_telegram_html

log = logging.getLogger(__name__)
COMMANDS = ("invite", "waitlist", "invites", "revoke", "approve", "limit", "admin")
CODE_HOURS = 20          # a link stops working 20 hours after it is made; make a fresh one when you need one
BUTTONS = {"inline_keyboard": [[{"text": "➕ New invite link", "callback_data": "adm:new"}],
                               [{"text": "📋 Open links", "callback_data": "adm:list"}, {"text": "⏳ Waitlist", "callback_data": "adm:wait"}]]}
MORE = {"inline_keyboard": [[{"text": "➕ Another link", "callback_data": "adm:new"}]]}
INVITE_BUTTON = "adm:invtg:"       # followed by a Telegram id: sends that person a one-use invite link
HELP = ("Smara admin:\n"
        "• /invite : ek invite code + link banata hai (aap kisi ko bhi forward kar sakte hain)\n"
        "• /invite 6765688446 naam : code banakar us Telegram user ko bot khud bhej deta hai\n"
        "• /waitlist : jinhone access maanga, har ek ke saath Approve/Invite button\n"
        "• /approve 9000000001 : WhatsApp waale ko seedha access (account turant banta hai)\n"
        "• /limit 9000000001 : kisi ki daily limit dekhiye ya badhaiye\n"
        "• /invites : jo codes abhi chal sakte hain\n"
        "• /revoke CODE : ek code band karta hai\n"
        "Har link banne ke 20 ghante baad apne aap band ho jata hai aur sirf ek insaan ke liye chalta hai. "
        "Koi judta hai to aapko yahin bata diya jata hai.")


def admin_ids(settings) -> set[int]:
    ids = set(getattr(settings, "admin_telegram_ids", ()) or ())
    if not ids and getattr(settings, "ops_telegram_chat_id", None):
        ids.add(int(settings.ops_telegram_chat_id))
    return ids


def is_admin(settings, chat_id: int) -> bool:
    return chat_id in admin_ids(settings)


def keys(choices: list[tuple[str, str]]) -> dict:
    """Telegram buttons under a message, one per row: [(callback data, label)]."""
    return {"inline_keyboard": [[{"text": label, "callback_data": data[:64]}] for data, label in choices]}


def _as_admin(chat_id: int):
    """The WhatsApp admin commands answer whoever sent them; this lets them answer a Telegram admin."""
    from types import SimpleNamespace
    return SimpleNamespace(sender=f"tg:{chat_id}", number_id=None, channel="telegram")


async def _reply(app, chat_id: int, text: str, keys: dict | None = None) -> None:
    payload = {"chat_id": chat_id, "text": to_telegram_html(text), "parse_mode": "HTML"}
    if keys is not None:
        payload["reply_markup"] = keys
    await app.state.tg.send(payload)


async def handle_callback(app, chat_id: int, data: str) -> bool:
    """A tap on one of the admin buttons. False if it is not an admin button or the person is not an admin."""
    if not data.startswith("adm:") or not is_admin(app.state.settings, chat_id):
        return False
    try:
        action = data[4:]
        if action == "new":
            await _invite(app, chat_id, "")
        elif action == "list":
            await _invites(app, chat_id)
        elif action == "wait":
            await _waitlist(app, chat_id)
        elif data.startswith(INVITE_BUTTON):
            await _invite(app, chat_id, data.removeprefix(INVITE_BUTTON))
        else:
            from src.ingest import admin_wa
            if data.startswith(admin_wa.APPROVE_BUTTON):
                await admin_wa._approve(app, _as_admin(chat_id), data.removeprefix(admin_wa.APPROVE_BUTTON))
            elif data.startswith(admin_wa.LIMIT_BUTTON):
                await admin_wa._limit(app, _as_admin(chat_id), " ".join(data.removeprefix(admin_wa.LIMIT_BUTTON).rsplit(":", 2)))
            else:
                return False
    except Exception:
        log.exception("admin button failed")
        await _reply(app, chat_id, "Ye nahi chala. Dobara try kijiye.")
    return True


async def handle(app, chat_id: int, text: str) -> bool:
    """True if `text` was an admin command from an admin (and was answered). Anything else is left to the normal flow."""
    cmd, _, rest = text.strip().partition(" ")
    name = cmd.lstrip("/").split("@")[0].lower()
    if not cmd.startswith("/") or name not in COMMANDS or not is_admin(app.state.settings, chat_id):
        return False
    rest = " ".join(rest.split())
    try:
        if name == "invite":
            await _invite(app, chat_id, rest)
        elif name == "waitlist":
            await _waitlist(app, chat_id)
        elif name == "invites":
            await _invites(app, chat_id)
        elif name == "revoke":
            await _revoke(app, chat_id, rest)
        elif name == "approve":
            from src.ingest import admin_wa
            await admin_wa._approve(app, _as_admin(chat_id), rest)
        elif name == "limit":
            from src.ingest import admin_wa
            await admin_wa._limit(app, _as_admin(chat_id), rest)
        else:
            await _reply(app, chat_id, HELP, BUTTONS)
    except Exception:
        log.exception("admin command failed")
        await _reply(app, chat_id, "Ye command nahi chala. Dobara try kijiye, ya server log dekhiye.")
    return True


async def _make_code(pool, label: str) -> tuple[str, datetime]:
    code = new_code("SMA")
    expires = datetime.now(timezone.utc) + timedelta(hours=CODE_HOURS)
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO invite_codes (code, label, max_uses, expires_at) VALUES (%s, %s, 1, %s)",
                           (code, label[:80], expires))
    return code, expires


def _till(expires: datetime) -> str:
    from src import clock
    return expires.astimezone(clock.IST).strftime("%d %b, %I:%M %p IST")


async def _invite(app, chat_id: int, rest: str) -> None:
    target, label = None, rest
    first, _, tail = rest.partition(" ")
    if re.fullmatch(r"\d{5,15}", first):
        target, label = int(first), tail
    code, expires = await _make_code(app.state.pool, label or (f"tg {target}" if target else f"admin invite {datetime.now(timezone.utc):%d %b %H:%M}"))
    link = f"https://t.me/{await app.state.tg.username()}?start={code}"
    if target is None:
        return await _reply(app, chat_id, f"Naya invite link (sirf ek insaan ke liye, {CODE_HOURS} ghante, {_till(expires)} tak):\n{link}\n\n"
                                          f"Unhe kahiye: pehle Telegram install karke login kar lein, phir link kholkar START dabayein. "
                                          f"Ya bot ko 'JOIN {code}' bhejein.", MORE)
    try:
        await app.state.tg.send({"chat_id": target, "disable_web_page_preview": True, "text": (
            "Hi! I'm Smara, an AI assistant. You now have access. To begin, open this link and tap Start: "
            f"\n{link}")})
    except httpx.HTTPError:
        return await _reply(app, chat_id, f"Code {code} ban gaya, lekin Telegram ne us user ko message nahi jaane diya "
                                          f"(unhone bot ko kabhi message nahi kiya, ya bot ko block kiya hai). Ye link unhe bhejiye:\n{link}")
    async with app.state.pool.connection() as conn:
        await conn.execute("UPDATE waitlist SET invited_at = now() WHERE phone = %s", (f"tg:{target}",))
    await _reply(app, chat_id, f"Invite {target} ko bhej diya ({code}, {_till(expires)} tak).", MORE)


async def _waitlist(app, chat_id: int) -> None:
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT phone, name, first_text, messages, created_at FROM waitlist WHERE invited_at IS NULL
                ORDER BY created_at DESC LIMIT 15""")).fetchall()
    if not rows:
        return await _reply(app, chat_id, "Waitlist khali hai.")
    from src.ingest import admin_wa
    lines, choices = [], []
    for r in rows:
        tg = r["phone"].startswith("tg:")
        who = r["phone"].removeprefix("tg:")
        label = r["name"] or (who if tg else f"+{who}")
        lines.append(f"• {label}{f' (Telegram {who})' if tg and r['name'] else ' (Telegram)' if tg else f' (WhatsApp +{who})' if r['name'] else ' (WhatsApp)'}: "
                     f"{r['messages']} msg, \"{(r['first_text'] or '')[:50]}\"")
        choices.append((INVITE_BUTTON + who, f"📨 Invite {label}"[:40]) if tg
                       else (admin_wa.APPROVE_BUTTON + who, f"✅ Approve {label}"[:40]))
    await _reply(app, chat_id, "Waitlist (nayi pehle):\n" + "\n".join(lines) + "\n\nButton dabate hi access mil jata hai.",
                 keys(choices))


async def _invites(app, chat_id: int) -> None:
    async with app.state.pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT code, label, uses, max_uses, expires_at FROM invite_codes
                WHERE revoked_at IS NULL AND uses < max_uses AND (expires_at IS NULL OR expires_at > now())
                ORDER BY created_at DESC LIMIT 15""")).fetchall()
    if not rows:
        return await _reply(app, chat_id, "Abhi koi chalne wala invite code nahi hai.", MORE)
    await _reply(app, chat_id, "Chalne wale codes:\n" + "\n".join(
        f"• {r['code']} ({r['label'] or 'no label'}), {r['uses']}/{r['max_uses']} used, "
        f"{_till(r['expires_at']) if r['expires_at'] else 'kabhi nahi'} tak" for r in rows), MORE)


async def _revoke(app, chat_id: int, rest: str) -> None:
    code = rest.strip().upper()
    if not re.fullmatch(r"[A-Z]{2,5}-[A-Z0-9]{4,6}", code):
        return await _reply(app, chat_id, "Aise likhiye: /revoke SMA-AB12")
    async with app.state.pool.connection() as conn:
        cur = await conn.execute("UPDATE invite_codes SET revoked_at = now() WHERE code = %s AND revoked_at IS NULL RETURNING code",
                                 (code,))
        done = await cur.fetchone()
    await _reply(app, chat_id, f"{code} band kar diya." if done else f"{code} nahi mila ya pehle se band hai.")


async def tell_admins_about_waitlist(app, m: dict, chat_id: int, text: str) -> None:
    """A stranger asked for access: the admins get one message with what is needed to invite them."""
    frm = m.get("from") or {}
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or "?"
    handle = f" (@{frm['username']})" if frm.get("username") else ""
    for admin in admin_ids(app.state.settings):
        try:
            await _reply(app, admin, f"Naya waitlist request: {name}{handle}, Telegram id {chat_id}.\n"
                                     f"Unhone likha: \"{text[:120]}\"\nInvite dabaiye, ya /invite {chat_id}",
                         keys([(f"{INVITE_BUTTON}{chat_id}", "📨 Invite")]))
        except Exception:
            log.warning("could not tell admin %s about the waitlist", admin)
