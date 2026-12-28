"""Thread A: owner messages are trusted. Buttons, sheet/bill uploads, digest requests, voice notes and files."""
import asyncio
import contextlib
from src import clock
import logging
from dataclasses import replace
from datetime import date, datetime, timezone

from src import chatlog, identity, prefs
from src.bridge.coordinator import decide_adjustment
from src.ingest.box_commands import decide_browser_task, handle_text
from src.ingest.importer import import_rows
from src.ingest.media import MediaError, clean_phone_caption, download_media, media_token, read_image, transcribe
from src.ingest import owner_file_commands as file_commands
from src.ingest import owner_files
from src.bridge import login
from src.ingest.payload import InboundMessage
from src.ingest.customer_number import add_number, parse_number_command
from src.ingest.reopen import parse_reopen_command, reopen_invoice
from src.ingest.guides import EXPORT_GUIDE
from src.ingest.telegram import link_message, unlink
from src.ingest.sheet_mapper import SheetRow, map_sheet_detail, parse_amount_paise, parse_date, parse_phone
from src.agent import waiting_cards
from src.agent_loop import attach_to_running, resume, start_session
from src.loop import review
from src.loop.digest import build_digest
from src.loop import checkin
from src.loop.reminders import decide_reminder
from src.loop.owner_channel import CHOICE_PREFIX, send_to_owner
from src.loop.whatsapp import text_message
from src.loop.llm import METER_FOR
from src.tenants import Tenant

log = logging.getLogger(__name__)
HELP = (f"{identity.ABOUT}\n\n"
        "Just talk to me, in English, Hindi or Hinglish, by text or voice note, or send a file and say what you need from it.\n\n"
        "I only act with your OK: nothing is sent to anyone or changed until you approve it.\n\n"
        f"Commands:\n{identity.COMMANDS}\n"
        "• 'export', 'sample': if you keep accounts, how to get a list out of Tally or Busy, "
        "and a sample file\n"
        "• 'telegram': connect Telegram (from WhatsApp)")
PC_LATER = ("Apne PC ka browser jodna Smara for Windows ke saath aayega, jo abhi jaldi aa raha hai. Tab tak main Smara ke apne cloud "
            "browser se websites dekhta hoon: bas bataiye kya dhoondhna ya check karna hai.")
EXPORT_CMDS = ("export", "tally export", "kaise bheju", "export guide")
SAMPLE_CMDS = ("sample", "sample file")
FILE_KINDS = ("document", "image", "video", "sticker")
VOICE_OFF = "Voice notes are not enabled on Smara yet. Please type your message instead."
VOICE_FAILED = "I could not turn that voice note into text right now. Please type it, or send it again."
VOICE_UNCLEAR = ("Is voice note mein mujhe koi saaf shabd nahi mile (shayad shor tha ya awaaz bahut dheemi thi). "
                 "Kripya type karke bhejiye, ya thodi shaant jagah se phone paas rakhkar dobara boliye.")
FILE_FAILED = "I could not download that file. Please send it again."
UNREADABLE_KINDS = ("unsupported", "unknown", "order")      # polls, view-once media and other things WhatsApp does not pass on
CANT_OPEN = "I can't open that kind of message. Please type it, or send it as a file, photo or voice note."
DEFAULT_MIME = {"image": "image/jpeg", "audio": "audio/ogg", "video": "video/mp4"}


async def handle_owner(app, tenant: Tenant, msg: InboundMessage) -> None:
    METER_FOR.set((str(tenant.id), None))          # reading a bill or voice note here counts against this account
    if msg.kind in UNREADABLE_KINDS and not msg.text and msg.size <= owner_files.MAX_BYTES:
        task = asyncio.create_task(_cant_open_unless_more(app, tenant, msg))   # waits a few seconds; WhatsApp is not kept waiting
        getattr(app.state, "bg", set()).add(task)
        return
    reply = await _route(app, tenant.id, msg)
    if reply:
        await send_to_owner(app, tenant, text_message(tenant.owner_phone, reply), kind="owner_text",
                            reply_channel=msg.channel, number_id=msg.number_id or None)


ALBUM_WAIT_S = 8      # WhatsApp sends a photo album as separate photos plus a part it cannot pass on, all within a few seconds


async def _more_came(pool, tenant_id: str, wait: float | None = None) -> bool:
    """True when the owner sent something else around the unreadable part: a photo album (12 Dec: five photos with a caption)
    came with an unreadable part, and "I can't open that kind of message" went out although the photos were read and answered."""
    await asyncio.sleep(ALBUM_WAIT_S if wait is None else wait)
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT 1 FROM chat_messages WHERE tenant_id = %s AND role = 'owner' AND created_at > now() - make_interval(secs => %s) LIMIT 1",
            (tenant_id, 2 * ALBUM_WAIT_S + 5))).fetchone()
    return row is not None


async def _last_smara_line(pool, tenant_id: str) -> str:
    """Smara's latest message to the owner in the last half hour ('' if none)."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT content FROM chat_messages WHERE tenant_id = %s AND role = 'smara' AND created_at > now() - interval '30 minutes' "
            "ORDER BY created_at DESC LIMIT 1", (tenant_id,))).fetchone()
    return row["content"] if row else ""


ROLE_TAP_WINDOW_S = 60


async def _role_tapped_just_now(pool, tenant_id: str) -> bool:
    """True when another of the welcome's role buttons was tapped in the last minute: its answer is already on the way."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "SELECT 1 FROM chat_messages WHERE tenant_id = %s AND role = 'owner' AND content = ANY(%s) "
            "AND created_at > now() - make_interval(secs => %s) LIMIT 1",
            (tenant_id, list(identity.ROLE_TAPS.values()), ROLE_TAP_WINDOW_S))).fetchone()
    return row is not None


async def _cant_open_unless_more(app, tenant: Tenant, msg: InboundMessage) -> None:
    if not await _more_came(app.state.pool, str(tenant.id)):
        await send_to_owner(app, tenant, text_message(tenant.owner_phone, CANT_OPEN), kind="owner_text",
                            reply_channel=msg.channel, number_id=msg.number_id or None)


async def _route(app, tenant_id: str, msg: InboundMessage) -> str | None:
    if msg.size > owner_files.MAX_BYTES:            # a file or voice note over the limit: said plainly, nothing is kept
        return owner_files.too_large_text(msg.size)
    spoken_note = msg.spoken
    if msg.kind in UNREADABLE_KINDS and not msg.text:       # said plainly: silence would look like Smara ignored them
        return CANT_OPEN
    if msg.kind == "audio" and msg.media_id:        # a voice note is read as if the owner had typed it
        spoken, reply = await _transcribe(app, msg)
        if reply:
            return reply
        msg = replace(msg, kind="text", text=spoken)
        spoken_note = True
    if msg.button_id and msg.channel != "app" and getattr(app.state, "pool", None) is not None:
        await chatlog.tapped(app.state.pool, tenant_id, msg.button_id)
    if msg.button_id and msg.button_id.startswith(CHOICE_PREFIX):     # a tap on a question's answer list: their own words
        msg = replace(msg, kind="text", text=msg.button_id[len(CHOICE_PREFIX):], button_id=None)
    if msg.kind == "text" and not msg.button_id and getattr(app.state, "pool", None) is not None:
        from src.bridge import pc_tasks           # a one-time code the PC asked for: straight to the PC, never logged
        if (sent := await pc_tasks.capture_otp(app, tenant_id, msg.text)):
            return sent
        from src.box import browser_codes         # the code a site sent for a sign-in Smara is doing: typed into that page
        if (sent := await browser_codes.capture(app, tenant_id, msg.text)):
            return sent
        if (sent := await pc_tasks.hold_code(app, tenant_id, msg.text)):      # the SMS came before the PC's question
            return sent
    if msg.kind == "text" and not msg.button_id and msg.text:      # a password, PIN, code or card pasted here is never kept
        from src.ingest import secrets_in_chat
        clean, kinds = secrets_in_chat.hide(msg.text, keep_password=secrets_in_chat.asked_for_file_password(
            await _last_smara_line(app.state.pool, tenant_id)) if getattr(app.state, "pool", None) is not None else False)
        if kinds:
            log.info("hid %s from an owner message", ", ".join(kinds))
            msg = replace(msg, text=clean + secrets_in_chat.note(kinds))
    sent_files = None
    if msg.uploads:
        msg, sent_files, problem = await _take_uploads(app, tenant_id, msg)
        if problem:
            return problem
    if not msg.button_id and getattr(app.state, "pool", None) is not None:   # what the owner said joins the log (taps do not)
        said = msg.text or (f"[{msg.kind}: {msg.filename or msg.kind}] {msg.caption}".strip() if msg.media_id else "")
        if sent_files:
            said = " ".join([f"[{_kind_of(f['mime'])}: {f['name']}]" for f in sent_files["items"]] + [msg.caption]).strip()
        await chatlog.record(app.state.pool, tenant_id, msg.channel, "owner", said,
                             kind="voice" if spoken_note else ("file" if msg.media_id or sent_files else "text"), ref=msg.wamid,
                             file=sent_files)
    if msg.kind == "text" and not msg.button_id and getattr(app.state, "pool", None) is not None:
        from src.bridge import pc_tasks           # "stop" / "deny" typed while a task is on the PC: that task stops now
        reply, go_on = await pc_tasks.typed_stop(app, tenant_id, msg.text)
        if not go_on:
            return reply
    if msg.button_id and msg.button_id.startswith("role:") and msg.button_id[5:] in identity.ROLE_TAPS             and getattr(app.state, "pool", None) is not None:
        # a tap on the welcome's "Student / I have a job / I run a business": saved as who they are, then it is their own words
        # (as if they had typed it) and goes on to the agent like any message, so the first tap is answered, not just noted
        said = identity.ROLE_TAPS[msg.button_id[5:]]
        second = await _role_tapped_just_now(app.state.pool, tenant_id)
        await prefs.put_person(app.state.pool, tenant_id, role=msg.button_id[5:], confirmed=True)
        await chatlog.record(app.state.pool, tenant_id, msg.channel, "owner", said, kind="text", ref=msg.wamid)
        if second:      # 12 Dec: both "I have a job" and "I run a business" tapped in one second got two welcomes; the first answers
            return None
        msg = replace(msg, kind="text", text=said, button_id=None)
    if msg.button_id and ":" in msg.button_id:
        action, ref = msg.button_id.split(":", 1)
        if action in ("approve", "reject"):
            r = await decide_adjustment(app.state.pool,
                                        tenant_id=tenant_id, adjustment_id=ref, approve=action == "approve")
            if r is None:
                return "That request was already handled or no longer exists."
            await resume(app, tenant_id, adjustment_id=ref, approved=r["approved"],   # agent waiting on it, if any
                         outcome={"owner_decision": "approved" if r["approved"] else "rejected",
                                  "invoice_ref": r["invoice_ref"], "ledger_updated": r["approved"]},
                         background=getattr(app.state, "agent_background", True))
            return f"{'Approved' if r['approved'] else 'Rejected'}: invoice {r['invoice_ref']}."
        if action in ("send", "own", "snooze", "paid"):
            return await decide_reminder(app, tenant_id, ref, action, datetime.now(timezone.utc)) \
                or "That reminder was already handled."
        if action in ("ag_ok", "ag_no", "ag_site"):   # ag_site: an old card; it approves this one step and grants nothing
            ok = await resume(app, tenant_id, sid=ref, approved=action != "ag_no",
                              background=getattr(app.state, "agent_background", True))
            return None if ok else "That was already handled."   # the resumed agent reports the outcome itself
        if action in ("bt_approve", "bt_reject"):
            return await decide_browser_task(app, tenant_id, msg.sender, ref, action == "bt_approve", number_id=msg.number_id,
                                             channel=msg.channel)
        if action == "pref":
            return await _pref_button(app, tenant_id, ref)
        if action in ("login_ok", "login_no"):          # the Yes / No under "Connect your PC?"
            return await login.answer(app.state.pool, tenant_id, action == "login_ok") or "That sign-in was already handled or has expired."
        if action in ("pc_ok", "pc_no"):                # an approval the owner's own PC asked for while running their task
            from src.bridge import pc_tasks
            return await pc_tasks.answer_button(app, tenant_id, ref, action == "pc_ok")
        if action in ("phone_ok", "phone_no"):          # the read-back card of a number heard in a voice note
            from src.agent.bookkeeping import decide_phone_card
            return await decide_phone_card(app, tenant_id, ref, action == "phone_ok")
        return None
    if msg.kind == "text" and not spoken_note:      # the exact phrases only (typed, in capitals): see src/erasure.py
        from src import erasure
        if erasure.is_account_confirm(msg.text):
            await erasure.handle_confirm(app, tenant_id, msg.channel)     # sends its own reply: the shop is gone afterwards
            return None
        if erasure.is_files_confirm(msg.text):
            return await erasure.delete_all_files(app, tenant_id)
    if msg.kind == "text" and msg.text.strip().startswith("/"):     # Telegram's '/' menu: '/files' is 'files'
        msg = replace(msg, text=msg.text.strip()[1:].split("@")[0] if " " not in msg.text.strip() else msg.text.strip()[1:])
    cmd = " ".join(msg.text.strip().lower().replace("'", "").split())
    if msg.kind == "text" and (login_code := login.parse_code(cmd)):
        from src.config import pc_allowed as _pc_allowed
        if not _pc_allowed(getattr(app.state, "settings", None), tenant_id) and not await login.is_phone(app.state.pool, login_code):
            return PC_LATER
        asked = await login.ask(app.state.pool, tenant_id, login_code)
        if asked.startswith(login.ASKING):                  # one tap to answer: Yes connects, No cancels (typing YES / NO still works)
            from src import tenants
            tenant = await tenants.by_id(app.state.pool, tenant_id)
            await send_to_owner(app, tenant, _buttons_card(tenant.owner_phone, asked, [("login_ok:1", "Yes, connect"), ("login_no:1", "No, cancel")]),
                                kind="owner_text", reply_channel=msg.channel)
            return None
        return asked
    if msg.kind == "text" and cmd in ("yes", "haan", "ha", "no", "nahi") and await login.has_asked(app.state.pool, tenant_id):
        return await login.answer(app.state.pool, tenant_id, cmd in ("yes", "haan", "ha"))
    if msg.kind == "text" and getattr(app.state, "pool", None) is not None and \
            (answer := waiting_cards.typed_answer(msg.text)) is not None and \
            (waiting := await waiting_cards.card_just_asked(app.state.pool, tenant_id)):
        # a plain yes or no typed right under a card is that card's tap: the run that asked goes on with what it was doing
        ok = await resume(app, tenant_id, sid=waiting, approved=answer, background=getattr(app.state, "agent_background", True))
        if ok:
            return None
    if msg.kind == "text" and (style := prefs.parse(msg.text)):
        return await _style(app, tenant_id, msg, *style)
    if msg.kind == "text" and getattr(app.state, "pool", None) is not None and \
            (chosen := await prefs.choose(app.state.pool, tenant_id, msg.text, msg.wamid)):
        return chosen
    if cmd in ("help", "commands", "menu"):
        return HELP
    if msg.kind == "text" and (cmd in ("skills", "my skills", "skill", "meri skills") or cmd.startswith("skill delete ")):
        from src.agent import skills
        if cmd.startswith("skill delete "):
            name = cmd[len("skill delete "):].strip()
            async with app.state.pool.connection() as conn:
                cur = await conn.execute("DELETE FROM owner_skills WHERE tenant_id = %s AND name = %s", (tenant_id, name))
            return f"Skill '{name}' hata di." if cur.rowcount else f"'{name}' naam ki koi skill nahi mili. 'skills' bhej kar list dekhiye."
        return skills.summary(await skills.own_skills(app.state.pool, tenant_id))
    from src.config import pc_allowed
    if len(cmd) <= 30 and (cmd in ("browser status", "browser") or any(
            k in cmd for k in ("pair browser", "pair pc", "connect browser", "browser pair"))) and \
            not pc_allowed(getattr(app.state, "settings", None), tenant_id):
        return PC_LATER
    if len(cmd) <= 30 and "unpair" not in cmd and any(k in cmd for k in ("pair browser", "pair pc", "connect browser", "browser pair", "pair new browser")):
        from src.bridge.device import online_device, paired_device, start_pairing
        if "new" not in cmd:
            if d := await online_device(app.state.pool, tenant_id):
                return f"Your PC browser ({d['name']}) is already connected. Nothing to do: just ask me what to look up or do."
            if d := await paired_device(app.state.pool, tenant_id):
                return (f"Your PC ({d['name']}) is already paired. Its helper starts by itself when the PC is on and when Smara "
                        "Desktop is open, so you do not need to type anything. Just switch the PC on. "
                        "(To connect a different PC, send 'pair new browser'.)")
        code = await start_pairing(app.state.pool, tenant_id)
        return (f"Browser pairing code: {code}\n(valid 1 hour, works once)\n\n"
                "On your PC open the Smara app > Settings > Browser, paste the code and press Pair. That is all: after this it "
                "starts by itself whenever the PC is on, and I will use your own browser (your logins stay on your PC).\n\n"
                f"No Smara for Windows? Run once: python smara_bridge.py pair --code {code} && python smara_bridge.py install-startup\n"
                "Send 'unpair browser' to disconnect.")
    if msg.kind == "text" and getattr(app.state, "pool", None) is not None:
        from src import desktop_download           # the Windows app: a one-time link for a person Smara already knows
        if desktop_download.is_command(cmd):
            return await desktop_download.reply_for(app, tenant_id)
    if cmd in ("desktop approvals", "approvals on desktop", "pc approvals", "desktop approval"):
        if not pc_allowed(getattr(app.state, "settings", None), tenant_id):
            return PC_LATER
        from src.bridge.approvals import start_pairing as start_approvals
        code = await start_approvals(app.state.pool, tenant_id)
        return (f"Smara for Windows approvals code: {code}\n(valid 1 hour, works once)\n\n"
                "On your PC open the Smara app > Approvals, paste the code and press Connect. Then steps on your PC "
                "(browser clicks, files in the Smara Shared folder) can be approved there as well as here; the first answer "
                "counts. Messages to customers and changes to your books are still approved here only.\n"
                "Send 'stop desktop approvals' to switch it off.")
    if cmd in ("stop desktop approvals", "desktop approvals off", "unpair desktop approvals"):
        from src.bridge.approvals import revoke as revoke_approvals
        n = await revoke_approvals(app.state.pool, tenant_id)
        return "Smara for Windows can no longer approve steps." if n else "Smara for Windows approvals were not switched on."
    if cmd in ("share desktop memory", "desktop memory on", "share memory with desktop"):
        from src.bridge import memory_share
        await memory_share.set_enabled(app.state.pool, tenant_id, True)
        return ("Memory sharing with Smara for Windows is ON. Notes your PC shares are kept apart, marked unverified, and never "
                "include passwords, keys, card numbers or OTPs. Send 'stop sharing desktop memory' to turn it off, or "
                "'forget desktop memory' to erase what your PC shared.")
    if cmd in ("stop sharing desktop memory", "desktop memory off", "stop desktop memory"):
        from src.bridge import memory_share
        await memory_share.set_enabled(app.state.pool, tenant_id, False)
        return "Memory sharing with Smara for Windows is OFF. Nothing more is shared either way. Send 'forget desktop memory' to erase what was shared."
    if cmd in ("forget desktop memory", "delete desktop memory"):
        from src.bridge import memory_share
        await memory_share.forget(app, tenant_id)
        return "Everything Smara for Windows shared has been erased."
    if cmd in ("sign out phones", "sign out phone", "sign out my phone", "signout phones"):        # a lost phone: cut off from here
        from src.phone.auth import sign_out
        n = await sign_out(app.state.pool, tenant_id)
        return "The Smara app is signed out on every phone." if n else "The Smara app is not signed in on any phone."
    if cmd in ("unpair browser", "disconnect browser"):
        from src.bridge.device import revoke_all
        from src.bridge.approvals import revoke as revoke_approvals
        n = await revoke_all(app.state.pool, tenant_id)
        await revoke_approvals(app.state.pool, tenant_id)      # a PC that is unpaired can not approve either
        return "Your PC browser is disconnected." if n else "No PC browser was connected."
    if cmd in ("browser status", "browser"):
        from src.bridge.device import online_device
        d = await online_device(app.state.pool, tenant_id)
        return f"Your PC browser is online ({d['name']})." if d else "Your PC browser is not connected. Send 'pair browser' to connect it; until then I use the server browser."
    from src import erasure
    if erasure.soft_account(cmd):                   # only explains: the account goes on the exact phrase (see above)
        return erasure.ASK_ACCOUNT
    if cmd in ("connect whatsapp", "whatsapp connect", "connect my whatsapp", "apna number jodo", "number connect karo"):
        from src.ingest.connect import configured, new_link
        if not configured(app.state.settings):
            return ("Apna khud ka WhatsApp number jodna abhi chalu nahi hua hai. Tab tak main customer ke liye message "
                    "likhkar de sakti hoon, aur aap use apne WhatsApp se bhej sakte hain.")
        link = await new_link(app.state.pool, app.state.settings, tenant_id)
        return ("Apna WhatsApp Business number Smara se jodne ke liye ye link kholiye (24 ghante, ek baar):\n"
                f"{link}\n\nAapke customers ko message aapke apne number se jayenge. Kuch bhi bina aapke tap ke nahi jata.")
    if msg.kind == "text" and (reply := await file_commands.handle(app, tenant_id, msg.text or "")):
        return reply
    if msg.kind == "text" and len(cmd) <= 40 and erasure.soft_files(cmd):
        return erasure.ASK_FILES
    reopen_ref = parse_reopen_command(msg.text)
    if reopen_ref:
        reply = await reopen_invoice(app.state.pool, tenant_id, reopen_ref)
        if reply:
            return reply
    number_cmd = parse_number_command(msg.text)
    if number_cmd:
        reply = await add_number(app.state.pool, tenant_id, *number_cmd)
        if reply:
            return reply
    if cmd in EXPORT_CMDS:
        return EXPORT_GUIDE
    if cmd in SAMPLE_CMDS:
        return await _send_sample(app, tenant_id, msg.channel)
    if msg.text.strip().lower() == "telegram":
        return await link_message(app, tenant_id)
    if msg.text.strip().lower() == "telegram off":
        return await unlink(app, tenant_id)
    if cmd in ("digest off", "summary off", "weekly off", "digest band", "digest band karo", "digest stop"):
        await review.set_digest(app.state.pool, tenant_id, False)
        return "Theek hai, ab main hafte ka summary aur daily alerts nahi bhejunga. Dobara chahiye to 'digest on' likhiye."
    if cmd in prefs.SUGGEST_OFF or cmd in prefs.SUGGEST_ON:
        await prefs.put_flags(app.state.pool, tenant_id, suggest=cmd in prefs.SUGGEST_ON)
        return prefs.SAID_SUGGEST_ON if cmd in prefs.SUGGEST_ON else prefs.SAID_SUGGEST_OFF
    if cmd in checkin.OFF_COMMANDS or cmd in checkin.ON_COMMANDS:
        await checkin.set_off(app.state.pool, tenant_id, cmd in checkin.OFF_COMMANDS)
        return checkin.SAID_OFF if cmd in checkin.OFF_COMMANDS else checkin.SAID_ON
    if cmd in ("digest on", "summary on", "weekly on", "digest chalu", "digest chalu karo", "digest start"):
        await review.set_digest(app.state.pool, tenant_id, True)
        reply = ("Done. Jab aapke records me kisi ka baaki ya supplier bill hoga, to har Monday uska summary aayega, aur kuch "
                 "zaroori hone par alert. 'digest' likhkar kabhi bhi dekh sakte hain.")
        if msg.channel == "whatsapp" and not getattr(app.state.settings, "wa_owner_template", ""):
            reply += " WhatsApp par ye tabhi pahunchta hai jab aapne pichhle 24 ghante me mujhe kuch likha ho."
        return reply
    if msg.kind == "text" and len(cmd) <= 60:      # 'signed-in sites', 'sign out of swiggy', 'sign out everywhere'
        from src.box import signin_link
        if (said := await signin_link.command(app, tenant_id, msg.text)):
            return said
        from src.accounts import google as google_account     # 'connected accounts', 'disconnect google'
        if (said := await google_account.command(app, tenant_id, msg.text)):
            return said
        from src.accounts import swiggy as swiggy_account     # 'disconnect swiggy'
        if (said := await swiggy_account.command(app, tenant_id, msg.text)):
            return said
    if cmd == "digest":                    # the full summary on demand: built from the ledger, no model
        digest = await build_digest(app.state.pool, tenant_id, clock.today())
        return digest
    if getattr(getattr(app.state, "llm", None), "enabled", False):
        return await _agent(app, tenant_id, msg)
    if msg.file_refs:                      # no model to read them with: they are kept, and said so
        return "Your files are saved. Send 'files' to see them."
    if msg.kind == "document":
        return await _sheet(app, tenant_id, msg)
    if msg.kind == "image":
        return await _bill(app, tenant_id, msg)
    if msg.kind == "text" and (reply := await handle_text(app, tenant_id, msg.sender, msg.text, number_id=msg.number_id,
                                                                    channel=msg.channel)):
        return reply
    if msg.kind == "text" and msg.text.lower().startswith("browse "):
        return None  # plan card already sent
    if msg.text.strip().lower() in ("digest", "summary", "overdue", "status"):
        digest = await build_digest(app.state.pool, tenant_id, clock.today())
        return digest
    return HELP


def _buttons_card(to: str, body: str, buttons: list[tuple[str, str]]) -> dict:
    return {"messaging_product": "whatsapp", "to": to, "type": "interactive", "interactive": {
        "type": "button", "body": {"text": body[:1000]},
        "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": t[:20]}} for i, t in buttons[:3]]}}}


async def _style(app, tenant_id: str, msg: InboundMessage, what: str, value: str | None) -> str | None:
    """The 'style' command: show the owner's reply setting with buttons, or change it."""
    pool = app.state.pool
    if what == "reset":
        await prefs.put(pool, tenant_id, language="auto", length="normal", note="")
        return "Reply setting wapas default par: bhasha Auto, lambai Normal, koi note nahi."
    if what == "note":
        if value and not prefs.is_valid_note(value):
            return f"Note {prefs.NOTE_MAX} characters tak ka ho, bina link ke."
        p = await prefs.put(pool, tenant_id, note=value or "")
        return ("Theek hai, aage se dhyan rakhunga: " + p["note"]) if p["note"] else "Note hata diya."
    if what == "set" and value:
        word = prefs.ALIASES[value]
        p = await prefs.put(pool, tenant_id, **({"length": word} if word in prefs.LENGTHS else {"language": word}))
        return "Ho gaya. " + prefs.summary(p)
    from src import tenants
    tenant = await tenants.by_id(pool, tenant_id)
    p = await prefs.get(pool, tenant_id)
    lang_row, len_row = prefs.button_rows()
    await send_to_owner(app, tenant, _buttons_card(tenant.owner_phone, f"{prefs.summary(p)}\n\nBhasha chuniye:", lang_row),
                        kind="owner_text", reply_channel=msg.channel)
    await send_to_owner(app, tenant, _buttons_card(tenant.owner_phone, "Jawab kitna lamba ho?", len_row),
                        kind="owner_text", reply_channel=msg.channel)
    return prefs.HELP


async def _pref_button(app, tenant_id: str, ref: str) -> str:
    kind, _, value = ref.partition(":")
    try:
        p = await prefs.put(app.state.pool, tenant_id, **({"language": value} if kind == "lang" else {"length": value}))
    except ValueError:
        return "Ye option ab nahi chalta. 'style' likhiye."
    return "Ho gaya. " + prefs.summary(p)


async def _send_sample(app, tenant_id: str, channel: str) -> str | None:
    """Send the fake sample outstanding list as a file. None means it was sent (no text reply needed)."""
    from src import tenants
    from src.ingest.guides import SAMPLE_CAPTION, SAMPLE_NAME, XLSX_MIME, sample_sheet_bytes
    from src.loop.owner_channel import send_document_to_owner
    data = sample_sheet_bytes()
    if data is None:
        return "Sample file abhi mere paas nahi hai. Apni Excel file bhejiye, ya 'export' likhiye."
    tenant = await tenants.by_id(app.state.pool, tenant_id)
    how = await send_document_to_owner(app, tenant, data, SAMPLE_NAME, XLSX_MIME, SAMPLE_CAPTION, reply_channel=channel)
    if how == "window_closed":
        return "Sample file bhejne ke liye pehle koi message likhiye, phir 'sample' bhejiye."
    return None


async def _transcribe(app, msg: InboundMessage) -> tuple[str, str | None]:
    """The spoken words, or ('', the reply to send) when the voice note cannot be used. Off until a Sarvam key is set."""
    s = app.state.settings
    if not s.sarvam_api_key:
        return "", VOICE_OFF
    try:
        data, mime = await fetch_media(app, msg)
    except MediaError as e:
        return "", str(e)
    except Exception:
        log.exception("owner voice note download failed")
        return "", VOICE_FAILED
    try:
        spoken = (await transcribe(s.sarvam_api_key, data, mime or "audio/ogg", url=s.sarvam_stt_url)).strip()
    except MediaError as e:                     # says what the owner can do (too long, or not a readable recording)
        return "", str(e)
    except Exception:
        log.exception("owner voice transcription failed")
        return "", VOICE_FAILED
    return (spoken, None) if spoken else ("", VOICE_UNCLEAR)


async def _agent(app, tenant_id: str, msg: InboundMessage) -> str | None:
    """Owner's free text or file starts (or continues) a trusted agent session; it replies itself.
    A message that arrives while a run is working on a task joins that run instead, and is read at its next step."""
    from src import tenants

    files, content = msg.file_refs, msg.text or ""
    if files:
        content = "\n".join([msg.caption] + [f"[The owner attached a file: file_ref={ref}; caption: "
                                             f"{'the words above' if msg.caption else '-'}]" for ref in files]).strip()
    elif msg.media_id and msg.kind in FILE_KINDS:
        try:
            data, _ = await fetch_media(app, msg)
        except MediaError as e:
            return str(e)
        except Exception:
            log.exception("owner file download failed")
            return FILE_FAILED
        try:
            ref = await asyncio.to_thread(owner_files.save, app.state.settings.owner_files_dir, tenant_id, file_name(msg), data)
        except owner_files.StorageFull as e:
            return str(e)
        except OSError:
            log.exception("could not keep an owner file")
            return FILE_FAILED
        files = (ref,)
        content = f"{content}\n[The owner attached a file: file_ref={ref}; caption: {msg.caption or '-'}]".strip()
    if not content:
        return None
    # One at a time per person: two messages a second apart (a forwarded booking and the question about it) both found no run
    # live, because the first run is marked live only after its instructions are built, and each started its own run and replied.
    background = getattr(app.state, "agent_background", True)
    # (The run goes to the background, so the lock is let go as soon as it is marked live. Where a run is awaited inline, as in
    # tests that send a message from inside a run, holding it would block that message instead of letting it join the run.)
    async with _start_lock(app, tenant_id) if background else contextlib.nullcontext():
        if await attach_to_running(app, tenant_id, content, files):
            return None
        tenant = await tenants.by_id(app.state.pool, tenant_id)
        await start_session(app, tenant=tenant, trust="TRUSTED", trigger="owner_message", content=content,
                            files=files, channel=msg.channel, background=background, message_ref=msg.wamid)
    return None


def _kind_of(mime: str) -> str:
    return {"image": "image", "video": "video"}.get((mime or "").split("/")[0], "document")


async def _take_uploads(app, tenant_id: str, msg: InboundMessage) -> tuple[InboundMessage, dict | None, str | None]:
    """The files of a message from the app go into the person's file space. Returns the message, what the log keeps so the app
    can show them again, and the sentence to answer with when they could not be kept."""
    from src.phone import channel
    try:
        kept = await asyncio.to_thread(channel.move_uploads, app.state.settings.owner_files_dir, tenant_id, msg.uploads)
    except (owner_files.StorageFull, MediaError) as e:
        return msg, None, str(e)
    except OSError:
        log.exception("could not keep files from the app")
        return msg, None, FILE_FAILED
    items = [{"token": f["ref"].split(":", 2)[1], "name": f["name"], "mime": f["mime"], "bytes": f["bytes"]} for f in kept]
    msg = replace(msg, uploads=(), file_refs=tuple(f["ref"] for f in kept), filename=kept[0]["name"], mime=kept[0]["mime"])
    return msg, {"items": items, "caption": msg.caption}, None


def _start_lock(app, tenant_id: str) -> asyncio.Lock:
    locks = getattr(app.state, "start_locks", None)
    if locks is None:
        locks = app.state.start_locks = {}
    return locks.setdefault(str(tenant_id), asyncio.Lock())


_EXT = {"image": ".jpg", "video": ".mp4", "sticker": ".webp", "audio": ".ogg"}


def file_name(msg: InboundMessage) -> str:
    """A safe name with an extension, so the agent and the sandbox can tell what kind of file it is."""
    import mimetypes
    from src.box.sandbox import safe_name
    name = safe_name(msg.filename) if msg.filename else ""
    if not name or "." not in name:
        ext = mimetypes.guess_extension((msg.mime or "").split(";")[0]) or _EXT.get(msg.kind, "")
        name = (name or {"image": "photo", "video": "video", "sticker": "sticker"}.get(msg.kind, "file")) + ext
    return name


async def fetch_media(app, msg: InboundMessage) -> tuple[bytes, str]:
    """An owner's file or voice note, from whichever channel it came by. Refused above the 20 MB limit on every channel."""
    limit = owner_files.MAX_BYTES
    if msg.size > limit:
        raise MediaError(owner_files.too_large_text(msg.size))
    mime = msg.mime or DEFAULT_MIME.get(msg.kind, "application/octet-stream")
    if msg.channel == "telegram":
        data = await app.state.tg.download(msg.media_id)          # Telegram itself refuses files over 20 MB
    else:
        return await download_media(await media_token(app, msg.number_id), msg.media_id, max_bytes=limit)
    if len(data) > limit:
        raise MediaError(owner_files.too_large_text(len(data)))
    return data, mime


async def _sheet(app, tenant_id: str, msg: InboundMessage) -> str:
    if not msg.filename.lower().endswith((".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".txt")):
        return "I can read .xlsx, .xls or .csv sheets. Please export your outstanding report in one of those."
    try:
        data, _ = await fetch_media(app, msg)
    except MediaError as e:
        return str(e)
    async with app.state.pool.connection() as conn:       # customers already on file supply missing mobile numbers
        known = {r["canonical_name"]: r["whatsapp_phone"] for r in await (await conn.execute(
            "SELECT canonical_name, whatsapp_phone FROM parties WHERE tenant_id = %s", (tenant_id,))).fetchall()}
    rows, skipped, sheets = map_sheet_detail(msg.filename, data, known)
    if not rows and any("split it" in x for x in skipped):
        return "Nothing imported: " + next(x for x in skipped if "split it" in x) + "."
    result = await import_rows(app.state.pool, tenant_id, rows) if rows else {"created": 0, "updated": 0}
    out = f"Imported {result['created']} new, {result['updated']} updated invoices."
    if len(sheets) > 1:
        out += "\nSheets read: " + ", ".join(f"{s['sheet']} ({s['rows']})" for s in sheets) + "."
    if result.get("first_reminders_over_days"):
        out += ("\nThat is a lot of overdue invoices, so I will ask you about the first reminders over "
                f"{result['first_reminders_over_days']} days, biggest dues first.")
    if result.get("not_scheduled"):
        out += (f"\n{result['not_scheduled']} smaller or older invoices are saved in your list, but I have not scheduled "
                "reminders for them yet.")
    if skipped:
        out += f"\nSkipped {len(skipped)}: " + "; ".join(skipped[:5])
    return out


async def _bill(app, tenant_id: str, msg: InboundMessage) -> str:
    try:
        data, mime = await fetch_media(app, msg)
    except MediaError as e:
        return str(e)
    ocr = await read_image(app.state.llm, data, mime)
    if not ocr:
        return "Bill reading is not configured yet. Please send the sheet instead."
    phone = parse_phone(clean_phone_caption(msg.caption)) or parse_phone(ocr.get("phone"))
    amount = parse_amount_paise(ocr.get("amount_rupees"))
    due = parse_date(ocr.get("due_date")) or clock.today()
    if ocr.get("kind") != "bill" or not (ocr.get("party") and amount and phone):
        return "I could not read a complete bill. Send it again with the customer's number as caption."
    ref = ocr.get("invoice_ref") or f"bill-{msg.wamid[-8:]}"
    r = await import_rows(app.state.pool, tenant_id, [SheetRow(ocr["party"], phone, ref, amount, due)])
    return f"Added invoice {ref} for {ocr['party']}." if r["created"] else f"Updated invoice {ref}."
