"""Swiggy from the chat, against a fake Swiggy (sign-in + MCP servers): connecting once, the renewal chain, 401 / 419 / 429, the
one approval card, the Rs 1,000 limit, an unclear answer that must never turn into a second order, and 'disconnect swiggy'
deleting what Smara had. All data is made up."""
import asyncio
import dataclasses
import json
import logging
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fake_swiggy import BASE, FakeSwiggy
from fastapi import FastAPI
from test_agent_db import OWNER, ScriptLLM, call, env, one, owner, say  # noqa: F401

from src import tenants, vault
from src.accounts import google, swiggy
from src.agent import actions
from src.agent.policy import SessionCtx, pre_tool_use
from src.agent.tools import TOOL_NAMES
from src.ingest.dispatch import dispatch

PLACE = {"action": "place_order", "address_id": "addr-home"}


@pytest.fixture
def sw(env, monkeypatch):
    monkeypatch.setenv("VAULT_MASTER_KEY", vault.new_master_key())
    monkeypatch.setenv("VAULT_MASTER_VERSION", "1")
    monkeypatch.delenv("VAULT_MASTER_KEY_FILE", raising=False)
    fake, slept = FakeSwiggy(), []

    async def no_wait(s):
        slept.append(s)
    monkeypatch.setattr(swiggy, "TRANSPORT", httpx.MockTransport(fake.handler))
    monkeypatch.setattr(swiggy, "_sleep", no_wait)
    for cache in (swiggy._META, swiggy._READY, swiggy._TRACKED, swiggy._SCHEMAS, swiggy._LOCKS):
        cache.clear()
    swiggy._LAST_PASS[0] = None
    env.app.state.settings = dataclasses.replace(env.app.state.settings, swiggy_base_url=BASE,
                                                 public_base_url="https://smara.test/smara")
    ctx = SimpleNamespace(trust="TRUSTED", id="chat-1", tenant_id=str(env.t.id))
    return SimpleNamespace(env=env, app=env.app, pool=env.pool, fake=fake, slept=slept, ctx=ctx, tid=str(env.t.id))


async def settle(app) -> None:
    while app.state.bg:
        await asyncio.gather(*list(app.state.bg))


async def chat_log(sw) -> str:
    async with sw.pool.connection() as c:
        rows = await (await c.execute("select role, content from chat_messages where tenant_id = %s order by id",
                                      (sw.tid,))).fetchall()
    return "\n".join(f"{r['role']}: {r['content']}" for r in rows)


async def linked(sw) -> None:
    await swiggy._store(sw.app, sw.tid, sw.fake.issue())


async def saved(sw) -> dict | None:
    raw = await vault.get_secret(sw.pool, sw.tid, swiggy.SECRET)
    return json.loads(raw) if raw else None


async def expire(sw) -> None:
    data = await saved(sw)
    data["expires_at"] = 0
    await vault.put_secret(sw.pool, sw.tid, swiggy.SECRET, json.dumps(data))


async def session_row(sw, status: str, messages: list) -> str:
    row = await one(sw.pool, "INSERT INTO agent_sessions (tenant_id, trust, trigger, status, messages) VALUES "
                             "(%s, 'TRUSTED', 'owner_message', %s, %s) RETURNING id", sw.tid, status, json.dumps(messages))
    return str(row["id"])


# ---------------------------------------------------------------- connecting

async def test_connect_once_on_swiggys_own_page_then_order_tools_work(sw, monkeypatch):
    resumed = []

    async def resume(app, row, text):
        resumed.append(text)
    import src.box.signin_link as sl
    monkeypatch.setattr(sl, "_resume", resume)
    await tenants.touch_owner_inbound(sw.pool, sw.env.t.id, "whatsapp")

    out = await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})
    assert out.get("needs") == "connect_account"                                  # not connected yet: told how
    out = await google.connect_account(sw.app, sw.ctx, {"provider": "swiggy", "why": "order your dinner"})
    assert out["sent"]
    body = sw.app.state.wa.sent[-1]["text"]["body"]
    assert "/account/connect/" in body and "OTP" in body and "never sees" in body and "1,000" in body and "Approve" in body
    token = body.split("/account/connect/")[1].split()[0]

    web = FastAPI()
    web.state = sw.app.state
    web.include_router(google.router)
    web.include_router(swiggy.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://smara.test") as phone:
        for _ in range(2):                                                        # a link preview and the person
            r = await phone.get(f"/account/connect/{token}")
            assert r.status_code == 302 and r.headers["location"].startswith(BASE + "/auth/authorize?")
        q = parse_qs(urlparse(r.headers["location"]).query)
        assert q["client_id"] == ["client-1"] and q["scope"] == ["mcp:tools"] and q["state"] == [token]
        assert q["code_challenge_method"] == ["S256"] and q["response_type"] == ["code"]
        assert q["redirect_uri"] == ["https://smara.test/smara/account/swiggy/callback"]
        assert len(sw.fake.registered) == 1                                     # Smara registers with Swiggy once, not per visit
        assert sw.fake.registered[0]["redirect_uris"] == ["https://smara.test/smara/account/swiggy/callback"]
        sw.fake.challenge = q["code_challenge"][0]
        assert (await phone.get(f"/account/google/callback?state={token}&code=good-code")).status_code == 410   # not Google's
        r = await phone.get(f"/account/swiggy/callback?state={token}&code=good-code")
        assert r.status_code == 200 and "Connected" in r.text and "Powered by Swiggy" in r.text
        assert (await phone.get(f"/account/swiggy/callback?state={token}&code=good-code")).status_code == 410   # once
    await asyncio.gather(*list(sw.app.state.bg))
    assert resumed and "Connected my Swiggy account" in resumed[0]
    assert (await saved(sw))["refresh_token"] == "rt-1"
    raw = await one(sw.pool, "select ciphertext from tenant_secrets where tenant_id = %s and name = %s", sw.env.t.id, swiggy.SECRET)
    assert b"rt-1" not in bytes(raw["ciphertext"]) and b"at-1" not in bytes(raw["ciphertext"])     # encrypted at rest
    assert (await google.connect_account(sw.app, sw.ctx, {"provider": "swiggy"})).get("already_connected")
    assert await swiggy.linked(sw.app, sw.tid)

    out = await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})
    assert [a["label"] for a in out["addresses"]] == ["Home: 12 Test Street, Testnagar", "Work: 4 Sample Road, Demo Park"]
    assert "0000000001" not in json.dumps(out) and "Powered by Swiggy" in out["show"]
    out = await swiggy.food(sw.app, sw.ctx, {"action": "search_restaurants", "query": "dal"})
    assert out.get("question") and len(out["addresses"]) == 2                    # two addresses, none clear: the person picks
    out = await swiggy.food(sw.app, sw.ctx, {"action": "search_restaurants", "query": "dal", "address_id": "addr-home"})
    assert [r["name"] for r in out["data"]["restaurants"]] == ["Test Dhaba"] and "closed" in out["closed_hidden"]
    out = await swiggy.food(sw.app, sw.ctx, {"action": "track", "order_id": "ord-1"})
    assert "PREPARING" in json.dumps(out) and "0000000002" not in json.dumps(out)       # no delivery partner's number
    again = await swiggy.food(sw.app, sw.ctx, {"action": "track", "order_id": "ord-1"})
    assert "every 10 seconds" in again["note"]
    assert sum(1 for c in sw.fake.calls if c[1] == "track_food_order") == 1     # not asked again within 10 s


async def test_declining_on_swiggys_page_keeps_nothing(sw, monkeypatch):
    resumed = []

    async def resume(app, row, text):
        resumed.append(text)
    import src.box.signin_link as sl
    monkeypatch.setattr(sl, "_resume", resume)
    await tenants.touch_owner_inbound(sw.pool, sw.env.t.id, "whatsapp")
    await google.connect_account(sw.app, sw.ctx, {"provider": "swiggy"})
    token = sw.app.state.wa.sent[-1]["text"]["body"].split("/account/connect/")[1].split()[0]
    web = FastAPI()
    web.state = sw.app.state
    web.include_router(swiggy.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web), base_url="https://smara.test") as phone:
        assert "Not connected" in (await phone.get(f"/account/swiggy/callback?state={token}&error=access_denied")).text
    await asyncio.gather(*list(sw.app.state.bg))
    assert resumed and "did not connect" in resumed[0] and await saved(sw) is None


async def test_switched_off_server_says_so_and_points_to_the_pc(sw):
    sw.app.state.settings = dataclasses.replace(sw.app.state.settings, swiggy_base_url="")
    out = await google.connect_account(sw.app, sw.ctx, {"provider": "swiggy"})
    assert "not switched on" in out["error"] and "run_on_pc" in out["error"]
    assert not await swiggy.linked(sw.app, sw.tid)


# ---------------------------------------------------------------- tokens: renewal chain, 401, 419

async def test_renewal_chain_always_keeps_the_newest_token(sw):
    await linked(sw)
    await expire(sw)
    outs = await asyncio.gather(*(swiggy.food(sw.app, sw.ctx, {"action": "addresses"}) for _ in range(3)))
    assert all(o.get("addresses") for o in outs)
    assert sw.fake.refreshes == 1                                  # three calls at once, one renewal (renewal tokens rotate)
    assert (await saved(sw))["refresh_token"] == "rt-2" and (await saved(sw))["access_token"] == "at-2"
    await expire(sw)
    assert (await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})).get("addresses")
    assert sw.fake.refreshes == 2 and (await saved(sw))["refresh_token"] == "rt-3"
    assert {"rt-1", "rt-2"}.isdisjoint(sw.fake.refresh)            # the old ones are dead at Swiggy: only the newest works

    sw.fake.fail.add("401_once")                                   # the token ran out between two calls: renewed once, asked again
    out = await swiggy.food(sw.app, sw.ctx, {"action": "search_restaurants", "query": "dal", "address_id": "addr-home"})
    assert out["data"]["restaurants"] and sw.fake.refreshes == 3 and (await saved(sw))["refresh_token"] == "rt-4"

    await expire(sw)
    sw.fake.fail.add("refresh_500_once")                           # Swiggy's sign-in hiccups: tried again after a short wait
    assert (await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})).get("addresses") and sw.slept


async def test_a_refused_renewal_means_connect_again(sw):
    await linked(sw)
    await expire(sw)
    sw.fake.refresh.clear()                                        # Swiggy no longer knows the renewal token (30 days passed)
    out = await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})
    assert out["needs"] == "connect_account" and await saved(sw) is None


async def test_419_session_revoked_needs_a_full_sign_in(sw):
    await linked(sw)
    sw.fake.fail.add("revoked")
    out = await swiggy.instamart(sw.app, sw.ctx, {"action": "search", "query": "milk", "address_id": "addr-home"})
    assert out["needs"] == "connect_account" and "ended" in out["error"]
    assert await saved(sw) is None and not await swiggy.linked(sw.app, sw.tid)


# ---------------------------------------------------------------- 429

async def test_429_waits_for_retry_after_within_the_30_second_budget(sw):
    await linked(sw)
    sw.fake.fail.add("429_once")
    out = await swiggy.food(sw.app, sw.ctx, {"action": "search_restaurants", "query": "dal", "address_id": "addr-home"})
    assert out["data"]["restaurants"] and sw.slept == [2.0]
    sw.fake.fail.add("429_once")
    sw.fake.retry_after = "45"                                     # longer than a person should wait: say so, do not sit
    out = await swiggy.food(sw.app, sw.ctx, {"action": "search_restaurants", "query": "dal", "address_id": "addr-home"})
    assert "busy" in out["error"] and "45" in out["error"] and sw.slept == [2.0]


# ---------------------------------------------------------------- the order: one card, the cap, one try

async def test_order_from_the_chat_shows_one_card_and_places_once(sw, monkeypatch):
    await linked(sw)
    remembered = []

    async def remember(*a, **k):
        remembered.append(a)
    from src.agent import memory_pass
    monkeypatch.setattr(memory_pass, "remember_from_turn", remember)
    llm = sw.app.state.llm = ScriptLLM(
        lambda m: call("swiggy_food", action="cart", address_id="addr-home"),
        lambda m: call("swiggy_food", action="place_order", address_id="addr-home"),
        lambda m: say("Ordered, pay cash on delivery." if llm.last_tool_result().get("ordered") is True else "Not ordered."))
    await dispatch(sw.app, owner("sw1", "mera dal makhani wala cart ghar pe order kar do"))
    assert sw.fake.placed() == 0                                                 # waits for the tap
    sid = (await one(sw.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"]
    card = sw.app.state.wa.to(OWNER)[-1]["interactive"]["body"]["text"]
    for words in ("Place this Swiggy order?", "Test Dhaba", "2 x Dal Makhani  ₹300", "4 x Butter Naan", "Item Total: ₹412",
                  "Delivery Fee | 2.5 kms: ₹30", "GST & Other Charges: ₹20", "Total to pay: ₹462", "Cash on Delivery",
                  "Home: 12 Test Street", "Powered by Swiggy"):                  # Swiggy's own words and amounts, as sent
        assert words in card, words
    await dispatch(sw.app, owner("sw2", button=f"ag_ok:{sid}"))
    await settle(sw.app)
    reply = sw.app.state.wa.sent[-1]["text"]["body"]
    assert sw.fake.placed() == 1 and reply == "Ordered, pay cash on delivery.\n\nPowered by Swiggy"   # said whose it is
    placed = [c for c in sw.fake.calls if c[1] == "place_food_order"][0][2]
    assert placed == {"addressId": "addr-home", "paymentMethod": "Cash"}
    await dispatch(sw.app, owner("sw3", button=f"ag_ok:{sid}"))                  # a double tap orders nothing more
    assert sw.fake.placed() == 1
    assert not remembered                                                        # a Swiggy turn keeps nothing in memory
    row = await one(sw.pool, "select outcome from swiggy_order_attempts where tenant_id = %s", sw.env.t.id)
    assert row["outcome"] == "placed"
    err = await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", dict(PLACE))
    assert "already placed" in err                                               # the same cart again: refused


async def test_a_turned_down_order_keeps_nothing_from_it(sw):
    await linked(sw)
    sw.app.state.llm = ScriptLLM(
        lambda m: call("swiggy_food", action="cart", address_id="addr-home"),
        lambda m: call("swiggy_food", action="place_order", address_id="addr-home"),
        lambda m: say("Okay, I did not order the Dal Makhani from Test Dhaba."))
    await dispatch(sw.app, owner("sw30", "mera cart ghar pe order kar do"))
    sid = (await one(sw.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"]
    assert "Dal Makhani" in await chat_log(sw)                                   # the open card is in their chat
    await dispatch(sw.app, owner("sw31", button=f"ag_no:{sid}"))
    await settle(sw.app)
    assert sw.fake.placed() == 0
    assert sw.app.state.wa.sent[-1]["text"]["body"].endswith("Powered by Swiggy")
    log = await chat_log(sw)
    for gone in ("Dal Makhani", "Test Dhaba", "12 Test Street", "₹462"):        # the card and the reply, blanked at once
        assert gone not in log, gone
    assert swiggy.CHAT_REMOVED in log and "mera cart ghar pe order kar do" in log  # the person's own words stay
    kept = (await one(sw.pool, "select messages::text m, status, pending from agent_sessions where id = %s", sid))
    assert "Dal Makhani" not in kept["m"] and "12 Test Street" not in kept["m"] and kept["pending"] is None
    for table in ("swiggy_order_attempts", "swiggy_sessions"):
        assert (await one(sw.pool, f"select count(*) n from {table}"))["n"] == 0, table


async def test_a_question_built_on_swiggys_results_says_powered_by_swiggy(sw):
    await linked(sw)
    sw.app.state.llm = ScriptLLM(
        lambda m: call("swiggy_food", action="search_restaurants", query="dal", address_id="addr-home"),
        lambda m: call("ask_owner", question="Which restaurant should I open?", options=["Test Dhaba", "Other"]))
    await dispatch(sw.app, owner("sw40", "dal makhani kahan se mangaun"))
    await settle(sw.app)
    assert "Which restaurant should I open? (Powered by Swiggy)" in json.dumps(sw.app.state.wa.sent[-1], ensure_ascii=False)
    noted = await one(sw.pool, "select used_at >= (select max(created_at) from chat_messages where role = 'smara') ok "
                               "from swiggy_sessions")
    assert noted["ok"]                                                           # the question is inside the clean-up window


async def test_orders_over_1000_rupees_are_refused_with_the_reason(sw):
    await linked(sw)
    sw.fake.food_cart["pricing"]["to_pay"] = 1180
    policy_ctx = SessionCtx(id="chat-1", tenant_id=sw.tid, trust="TRUSTED")
    assert pre_tool_use(policy_ctx, "swiggy_food", dict(PLACE), TOOL_NAMES).verdict == "approve"
    args = dict(PLACE)
    err = await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args)
    assert "₹1180" in err and "1,000" in err and "_order" not in args and sw.fake.placed() == 0

    sw.fake.food_cart["pricing"]["to_pay"] = 462                                 # approved at 462, the cart grew after the card
    args = dict(PLACE)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args) is None
    sw.fake.food_cart["pricing"]["to_pay"] = 1180
    tenant = await tenants.by_id(sw.pool, sw.tid)
    out = await actions.execute_approved(sw.app, sw.ctx, tenant, "swiggy_food", args)
    assert out["ordered"] is False and "changed" in out["error"] and sw.fake.placed() == 0

    sw.fake.payment_methods = ["UPI"]                                             # no Cash on Delivery: Smara does not pay
    err = await actions.validate_gated(sw.app, sw.ctx, "swiggy_instamart", dict(PLACE))
    assert "Cash on Delivery" in err


async def test_an_unclear_answer_never_turns_into_a_second_order(sw):
    await linked(sw)
    tenant = await tenants.by_id(sw.pool, sw.tid)
    sw.fake.fail.add("place_502_hidden")                         # Swiggy took the order, but answered 502 and does not list it yet
    args = dict(PLACE)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args) is None
    out = await actions.execute_approved(sw.app, sw.ctx, tenant, "swiggy_food", args)
    assert out["ordered"] == "unclear" and "Swiggy app" in out["note"] and sw.fake.placed() == 1
    assert swiggy.ORDER_CHECK_WAIT_S in sw.slept                                 # looked at the orders after a short wait

    again = dict(PLACE)                                                          # the model tries again: no card, no order
    err = await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", again)
    assert "Swiggy app" in err and "_order" not in again and sw.fake.placed() == 1
    sw.fake.orders += sw.fake.hidden_orders                                      # now Swiggy lists it: still refused
    err = await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", dict(PLACE, checked_swiggy_app=False))
    assert "active order" in err and sw.fake.placed() == 1

    sw.fake.orders.clear()                                                       # the person checked: it is not there
    sw.fake.fail.clear()
    args = dict(PLACE, checked_swiggy_app=True)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args) is None
    assert "no clear answer" in swiggy.card_text(args["_order"])                 # the new card warns them first
    assert sw.fake.placed() == 1                                                 # and nothing is placed without their tap


async def test_an_error_answer_for_an_order_that_went_through_is_found_in_the_orders(sw):
    await linked(sw)
    tenant = await tenants.by_id(sw.pool, sw.tid)
    sw.fake.fail.add("place_502")                                # placed, answer lost, but it is in Swiggy's list
    args = dict(PLACE)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args) is None
    out = await actions.execute_approved(sw.app, sw.ctx, tenant, "swiggy_food", args)
    assert out["ordered"] is True and sw.fake.placed() == 1                      # found, never placed twice


async def test_the_handshake_and_clean_up_also_run_on_a_machine_that_just_started(sw, monkeypatch):
    await linked(sw)
    monkeypatch.setattr(swiggy.time, "monotonic", lambda: 120.0)           # up for two minutes: a fresh runner, a rebooted server
    await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})
    assert any(c[1] == "get_addresses" for c in sw.fake.calls) and (sw.tid, "food") in swiggy._READY
    swiggy._READY.clear()
    assert swiggy._LAST_PASS[0] is None
    await swiggy.clean_up(sw.app)
    assert swiggy._LAST_PASS[0] == 120.0                                       # the first pass is not skipped


async def test_an_order_that_never_reached_swiggy_is_plainly_not_ordered(sw, monkeypatch):
    await linked(sw)
    tenant = await tenants.by_id(sw.pool, sw.tid)
    read_cart, fault = swiggy._cart, {}

    async def cart_then_fault(*a, **k):                          # the cart is read again fine, then the order step fails
        out = await read_cart(*a, **k)
        if fault.get("name") == "init_502":
            swiggy._READY.clear()
        if fault:
            sw.fake.fail.add(fault["name"])
        return out

    monkeypatch.setattr(swiggy, "_cart", cart_then_fault)
    for name in ("unreachable", "init_502"):                     # no connection, or the handshake before the order failed
        fault.clear()
        args = dict(PLACE)
        assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", args) is None
        fault["name"] = name
        out = await actions.execute_approved(sw.app, sw.ctx, tenant, "swiggy_food", args)
        sw.fake.fail.clear()
        assert out["ordered"] is False and "could not be reached" in out["error"] and sw.fake.placed() == 0
        assert swiggy.ORDER_CHECK_WAIT_S not in sw.slept                         # nothing to look for: it was never sent
        assert (await one(sw.pool, "select count(*) n from swiggy_order_attempts"))["n"] == 0   # nothing kept of it
    fault.clear()
    monkeypatch.setattr(swiggy, "_cart", read_cart)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_food", dict(PLACE)) is None   # no "check the app" block


async def test_instamart_order_card_and_checkout(sw):
    await linked(sw)
    tenant = await tenants.by_id(sw.pool, sw.tid)
    args = dict(PLACE)
    assert await actions.validate_gated(sw.app, sw.ctx, "swiggy_instamart", args) is None
    card = swiggy.card_text(args["_order"])
    assert "Place this Instamart order?" in card and "2 x Toned Milk 500 ml" in card and "Total to pay: ₹ 74" in card
    assert "Powered by Instamart" in card
    out = await actions.execute_approved(sw.app, sw.ctx, tenant, "swiggy_instamart", args)
    assert out["ordered"] is True and sw.fake.placed("checkout") == 1


# ---------------------------------------------------------------- Swiggy's data: logs, memory, old chats, unlink

async def test_logs_carry_no_swiggy_data(sw, caplog):
    await linked(sw)
    caplog.set_level(logging.INFO, logger="src.accounts.swiggy")
    await swiggy.food(sw.app, sw.ctx, {"action": "addresses"})
    await swiggy.food(sw.app, sw.ctx, {"action": "cart", "address_id": "addr-home"})
    text = caplog.text
    assert "swiggy call cid=" in text and "sha256:" in text and "tool=get_food_cart" in text
    for secret in ("12 Test Street", "0000000001", "Dal Makhani", "at-1", "rt-1", sw.tid):
        assert secret not in text, secret


async def test_a_swiggy_turn_writes_nothing_to_memory(sw):
    await linked(sw)
    llm = sw.app.state.llm = ScriptLLM(
        lambda m: call("swiggy_food", action="addresses"),
        lambda m: call("write_continuum_evidence", party_id="shop", text="Home is 12 Test Street"),
        lambda m: say("Done."))
    await dispatch(sw.app, owner("sw9", "meri swiggy addresses dikhao aur yaad rakho"))
    assert "for the order only" in llm.last_tool_result()["error"]
    assert (await one(sw.pool, "select count(*) n from continuum_outbox c where c::text like '%%Test Street%%'"))["n"] == 0


def _swiggy_chat() -> list:
    return [{"role": "system", "content": "x"}, {"role": "user", "content": "order dal"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {
                "name": "swiggy_food", "arguments": json.dumps({"action": "cart", "address_id": "addr-home"})}}]},
            {"role": "tool", "tool_call_id": "c1", "content": json.dumps({"items": ["Dal Makhani"], "address": "12 Test Street"})},
            {"role": "assistant", "content": "Your cart has Dal Makhani."}]


async def test_quiet_conversations_lose_swiggys_answers_and_a_running_one_waits(sw):
    done = await session_row(sw, "DONE", _swiggy_chat())
    running = await session_row(sw, "RUNNING", _swiggy_chat())
    fresh = await session_row(sw, "DONE", _swiggy_chat())
    async with sw.pool.connection() as c:
        for sid, ago in ((done, "3 hours"), (running, "3 hours"), (fresh, "10 minutes")):
            await c.execute(f"INSERT INTO swiggy_sessions (session_id, tenant_id, used_at) VALUES (%s, %s, now() - interval '{ago}')",
                            (sid, sw.tid))
    assert await swiggy.forget_conversations(sw.app) == 1
    msgs = lambda sid: one(sw.pool, "select messages::text m from agent_sessions where id = %s", sid)
    assert "12 Test Street" not in (await msgs(done))["m"] and "no longer kept" in (await msgs(done))["m"]
    assert "Dal Makhani" not in (await msgs(done))["m"] and swiggy.CHAT_REMOVED in (await msgs(done))["m"]   # its reply too
    assert "order dal" in (await msgs(done))["m"]                                # the person's own words stay
    assert "12 Test Street" in (await msgs(running))["m"] and "12 Test Street" in (await msgs(fresh))["m"]
    left = await one(sw.pool, "select count(*) n from swiggy_sessions")
    assert left["n"] == 2


async def test_an_order_card_nobody_tapped_ends_with_the_clean_up(sw):
    await linked(sw)
    sw.app.state.llm = ScriptLLM(lambda m: call("swiggy_food", action="place_order", address_id="addr-home"))
    await dispatch(sw.app, owner("sw20", "order my cart home"))
    row = await one(sw.pool, "select id, pending::text p from agent_sessions where status = 'WAITING_APPROVAL'")
    assert "Dal Makhani" in row["p"]
    async with sw.pool.connection() as c:                                       # hours pass; a reply sent by WhatsApp kept
        await c.execute("UPDATE swiggy_sessions SET since = now() - interval '3 hours 1 minute', used_at = now() - interval '3 hours'")
        await c.execute("UPDATE chat_messages SET created_at = now() - interval '3 hours' WHERE tenant_id = %s", (sw.tid,))
        await c.execute("INSERT INTO outbound_messages (msg_id, tenant_id, kind, to_phone, status, payload, created_at) VALUES "
                        "('wamid.t1', %s, 'owner_text', 'x', 'sent', '{\"text\": \"Dal Makhani\"}', now() - interval '3 hours')",
                        (sw.tid,))
    assert await swiggy.forget_conversations(sw.app) == 1
    assert (await one(sw.pool, "select payload from outbound_messages where msg_id = 'wamid.t1'"))["payload"] is None
    after = await one(sw.pool, "select status, pending from agent_sessions where id = %s", row["id"])
    assert after["status"] == "DONE" and after["pending"] is None
    log = await chat_log(sw)
    assert "Dal Makhani" not in log and "12 Test Street" not in log and swiggy.CHAT_REMOVED in log   # the untapped card
    await dispatch(sw.app, owner("sw21", button=f"ag_ok:{row['id']}"))           # a tap hours later orders nothing
    assert sw.fake.placed() == 0


async def test_disconnect_swiggy_ends_the_session_and_deletes_what_smara_had(sw):
    await linked(sw)
    await tenants.touch_owner_inbound(sw.pool, sw.env.t.id, "whatsapp")
    sid = await session_row(sw, "DONE", _swiggy_chat())
    ctx = SimpleNamespace(trust="TRUSTED", id=sid, tenant_id=sw.tid)
    assert (await swiggy.food(sw.app, ctx, {"action": "addresses"})).get("addresses")      # notes the chat for clean-up
    async with sw.pool.connection() as c:
        await c.execute("INSERT INTO swiggy_order_attempts (tenant_id, service, cart_hash, outcome) VALUES (%s, 'food', 'h', 'placed')",
                        (sw.tid,))
    await dispatch(sw.app, owner("sw10", "disconnect swiggy"))
    assert "Disconnected Swiggy" in sw.app.state.wa.sent[-1]["text"]["body"]
    assert sw.fake.logouts == 1 and await saved(sw) is None
    for table in ("swiggy_order_attempts", "swiggy_sessions"):
        assert (await one(sw.pool, f"select count(*) n from {table}"))["n"] == 0, table
    assert "12 Test Street" not in (await one(sw.pool, "select messages::text m from agent_sessions where id = %s", sid))["m"]
    out = await swiggy.food(sw.app, ctx, {"action": "addresses"})
    assert out["needs"] == "connect_account"
    assert await swiggy.command(sw.app, sw.tid, "disconnect swiggy") == "Your Swiggy account is not connected."


async def test_connected_accounts_lists_swiggy(sw):
    await linked(sw)
    said = await google.command(sw.app, sw.tid, "connected accounts")
    assert "Swiggy" in said and "disconnect swiggy" in said
