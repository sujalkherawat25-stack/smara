"""The people who run Smara invite others from Telegram; strangers land on the waitlist and the admins are told."""
import httpx
from test_phase_b_db import make_app, one, pool  # noqa: F401

from src.ingest import admin_tg
from src.ingest import telegram as tgmod

ADMIN, STRANGER, OTHER = 5447631816, 6765688446, 777000111
_n = iter(range(1, 10_000))


def msg(text, chat, first_name="Asha", username=None):
    frm = {"id": chat, "first_name": first_name, **({"username": username} if username else {})}
    return {"message": {"message_id": next(_n), "chat": {"id": chat, "type": "private"}, "from": frm, "text": text}}


def texts(app, chat):
    return [m["text"] for m in app.state.tg.sent if m["chat_id"] == chat]


async def test_the_admin_makes_an_invite_link_and_lists_and_revokes_codes(pool):
    app = make_app(pool, ops_telegram_chat_id=ADMIN)                     # the ops chat is the admin when no list is set
    await tgmod.handle_update(app, msg("/invite Ramesh Hardware", ADMIN))
    reply = texts(app, ADMIN)[-1]
    assert "https://t.me/smara_test_bot?start=SMA-" in reply
    code = reply.split("start=")[1].split()[0].split("\n")[0]
    row = await one(pool, "select label, max_uses from invite_codes where code = %s", code)
    assert row["label"] == "Ramesh Hardware" and row["max_uses"] == 1
    await tgmod.handle_update(app, msg("/invites", ADMIN))
    assert code in texts(app, ADMIN)[-1]
    await tgmod.handle_update(app, msg(f"/revoke {code}", ADMIN))
    assert "band kar diya" in texts(app, ADMIN)[-1]
    assert (await one(pool, "select revoked_at is not null as r from invite_codes where code = %s", code))["r"] is True


async def test_an_admin_invite_with_a_telegram_id_sends_the_link_to_that_person(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("hello", STRANGER))               # a stranger writes first: waitlist
    assert "waitlist" in texts(app, STRANGER)[-1]
    assert f"/invite {STRANGER}" in texts(app, ADMIN)[-1] and "Telegram id" in texts(app, ADMIN)[-1]   # the admin is told
    await tgmod.handle_update(app, msg(f"/invite {STRANGER}", ADMIN))
    sent = texts(app, STRANGER)[-1]
    assert "https://t.me/smara_test_bot?start=SMA-" in sent and "You now have access" in sent
    assert (await one(pool, "select invited_at is not null as i from waitlist where phone = %s", f"tg:{STRANGER}"))["i"] is True
    assert "bhej diya" in texts(app, ADMIN)[-1]


async def test_a_stranger_hears_they_are_on_the_waitlist_once_in_full_and_then_briefly(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("hi", OTHER, first_name="Meera", username="meera_k"))
    first = texts(app, OTHER)[-1]
    assert "on the waitlist" in first and "AI agent" in first
    note = texts(app, ADMIN)[-1]
    assert "Meera" in note and "@meera_k" in note and str(OTHER) in note
    await tgmod.handle_update(app, msg("hello again", OTHER))
    assert texts(app, OTHER)[-1].startswith("You're still on the waitlist") and len(texts(app, ADMIN)) == 1   # no second alert
    await tgmod.handle_update(app, msg("/waitlist", ADMIN))
    assert str(OTHER) in texts(app, ADMIN)[-1] and "2 msg" in texts(app, ADMIN)[-1]


async def test_admin_commands_do_nothing_for_anyone_else(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("/invite", STRANGER))             # not an admin: it is just a stranger's message
    assert "https://t.me" not in " ".join(texts(app, STRANGER))
    assert (await one(pool, "select count(*) as n from invite_codes"))["n"] == 0
    assert (await one(pool, "select count(*) as n from waitlist"))["n"] == 1


async def test_when_telegram_refuses_the_message_the_admin_gets_the_link_to_forward(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    real_send = app.state.tg.send

    async def refusing(payload):
        if payload["chat_id"] == OTHER:
            raise httpx.HTTPStatusError("403", request=httpx.Request("POST", "http://x"), response=httpx.Response(403))
        await real_send(payload)
    app.state.tg.send = refusing
    await tgmod.handle_update(app, msg(f"/invite {OTHER}", ADMIN))
    reply = texts(app, ADMIN)[-1]
    assert "message nahi jaane diya" in reply and "https://t.me/smara_test_bot?start=SMA-" in reply


def test_admin_ids_come_from_the_list_or_else_the_ops_chat():
    from src.config import Settings
    assert admin_tg.admin_ids(Settings(admin_telegram_ids=(1, 2), ops_telegram_chat_id=3)) == {1, 2}
    assert admin_tg.admin_ids(Settings(ops_telegram_chat_id=3)) == {3}
    assert admin_tg.admin_ids(Settings()) == set()


def tap(data, chat):
    return {"callback_query": {"id": f"cb{next(_n)}", "data": data, "message": {"chat": {"id": chat, "type": "private"}, "message_id": 1}}}


async def test_a_fresh_link_lasts_twenty_hours_and_one_tap_makes_another(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("/admin", ADMIN))
    keys = [b["callback_data"] for row in app.state.tg.sent[-1]["reply_markup"]["inline_keyboard"] for b in row]
    assert "adm:new" in keys                                                    # the admin menu has a New invite link button
    await tgmod.handle_update(app, tap("adm:new", ADMIN))
    reply = texts(app, ADMIN)[-1]
    assert "20 ghante" in reply and "https://t.me/smara_test_bot?start=SMA-" in reply
    assert app.state.tg.sent[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "adm:new"     # and a button for the next one
    code = reply.split("start=")[1].split()[0].split("\n")[0]
    row = await one(pool, "select extract(epoch from (expires_at - created_at)) / 3600 as hours, max_uses from invite_codes where code = %s", code)
    assert 19.99 < float(row["hours"]) < 20.01 and row["max_uses"] == 1
    await tgmod.handle_update(app, tap("adm:new", ADMIN))
    assert (await one(pool, "select count(*) as n from invite_codes"))["n"] == 2


async def test_the_admin_buttons_do_nothing_for_anyone_else(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, tap("adm:new", STRANGER))
    assert (await one(pool, "select count(*) as n from invite_codes"))["n"] == 0
    assert not texts(app, STRANGER)


async def test_the_admins_are_told_who_joined_through_which_link_and_the_dashboard_shows_it(pool):
    from src import ops_summary
    app = make_app(pool, admin_telegram_ids=(ADMIN,), ops_telegram_chat_id=ADMIN)
    await tgmod.handle_update(app, msg("/invite Ramesh Hardware", ADMIN))
    code = texts(app, ADMIN)[-1].split("start=")[1].split()[0].split("\n")[0]
    await tgmod.handle_update(app, msg(f"/start {code}", OTHER, first_name="Ramesh"))
    note = texts(app, ADMIN)[-1]
    assert "Ramesh" in note and code in note and "Ramesh Hardware" in note and "0 invite link khule" in note
    out = await ops_summary.build(pool, 30, {"ok": True})
    link = next(x for x in out["invite_links"] if x["label"] == "Ramesh Hardware")
    assert link["status"] == "used" and link["joined_name"] == "Ramesh" and code not in str(link)       # who joined, and no full code
    await tgmod.handle_update(app, msg("/invite Meera", ADMIN))
    out = await ops_summary.build(pool, 30, {"ok": True})
    assert next(x for x in out["invite_links"] if x["label"] == "Meera")["status"] == "open"


async def test_an_expired_link_is_refused_and_shown_as_expired(pool):
    from src import ops_summary
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("/invite Late Lala", ADMIN))
    code = texts(app, ADMIN)[-1].split("start=")[1].split()[0].split("\n")[0]
    async with pool.connection() as c:
        await c.execute("update invite_codes set expires_at = now() - interval '1 minute' where code = %s", (code,))
    await tgmod.handle_update(app, msg(f"/start {code}", OTHER))
    assert "expired or was already used" in texts(app, OTHER)[-1] and "WhatsApp" not in texts(app, OTHER)[-1]
    assert str(OTHER) in texts(app, ADMIN)[-1] and "used or expired invite link" in texts(app, ADMIN)[-1]    # the admins can answer with one tap
    assert (await one(pool, "select count(*) as n from tenants"))["n"] == 0
    out = await ops_summary.build(pool, 30, {"ok": True})
    assert next(x for x in out["invite_links"] if x["label"] == "Late Lala")["status"] == "expired"


async def test_a_telegram_request_comes_with_an_invite_button_that_sends_the_link(pool):
    app = make_app(pool, admin_telegram_ids=(ADMIN,))
    await tgmod.handle_update(app, msg("hello", STRANGER))
    note = [m for m in app.state.tg.sent if m["chat_id"] == ADMIN][-1]
    (tap,) = [b["callback_data"] for row in note["reply_markup"]["inline_keyboard"] for b in row]
    assert tap == f"adm:invtg:{STRANGER}"
    await tgmod.handle_update(app, msg("/waitlist", ADMIN))
    listing = [m for m in app.state.tg.sent if m["chat_id"] == ADMIN][-1]
    assert [b["callback_data"] for row in listing["reply_markup"]["inline_keyboard"] for b in row] == [tap]
    assert await admin_tg.handle_callback(app, ADMIN, tap)
    assert "You now have access" in texts(app, STRANGER)[-1]
    assert (await one(pool, "select invited_at is not null as i from waitlist where phone = %s", f"tg:{STRANGER}"))["i"] is True
    assert not await admin_tg.handle_callback(app, OTHER, tap)                   # not an admin: nothing happens
