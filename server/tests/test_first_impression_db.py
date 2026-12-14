"""The first minutes with Smara: the welcome with three taps, a tap becoming the person's own words, and the numbers that say
how each way in turned into a first message. All names are made up."""
from test_agent_db import OWNER, ScriptLLM, env, one, say  # noqa: F401
from test_agent_db import owner as typed
from test_public_number_db import NEW, make_code, text

from src import chatlog, identity, ops_summary, prefs, tenants
from src.ingest.dispatch import dispatch


async def person(env):
    return await prefs.get(env.pool, env.t.id)


def said_to(env, to):
    return [m for m in env.app.state.wa.sent if m["to"] == to]


async def test_joining_with_a_code_sends_one_welcome_with_the_three_taps(env):
    code = await make_code(env)
    await dispatch(env.app, text("w1", f"JOIN {code}"))
    sent = said_to(env, NEW)
    assert len(sent) == 1 and sent[0]["type"] == "interactive"
    assert [b["reply"]["id"] for b in sent[0]["interactive"]["action"]["buttons"]] == ["role:student", "role:job", "role:business"]
    assert sent[0]["interactive"]["body"]["text"] == identity.welcome("")             # no name was shown: no name is used


async def test_a_tap_on_the_welcome_saves_who_they_are_and_is_answered_like_their_own_message(env):
    env.app.state.llm = ScriptLLM(say("Lovely. What are you studying right now?"))
    await dispatch(env.app, typed("t1", button="role:student"))
    p = await person(env)
    assert p["role"] == "student" and p["role_confirmed"] is True                    # a tap is an answer, not a guess
    asked = env.app.state.llm.seen[0]
    assert any("I'm a student." in str(m.get("content")) for m in asked if m["role"] == "user")
    assert "studying" in asked[0]["content"] and "not known yet" not in asked[0]["content"]
    assert said_to(env, OWNER)[-1]["text"]["body"].startswith("Lovely.")              # answered, not just noted
    row = await one(env.pool, "select content from chat_messages where tenant_id = %s and role = 'owner' order by created_at desc limit 1",
                    env.t.id)
    assert row["content"] == "I'm a student."


async def test_each_of_the_three_taps_is_their_own_words(env, monkeypatch):
    from src.ingest import owner_flow
    monkeypatch.setattr(owner_flow, "ROLE_TAP_WINDOW_S", 0)          # taps far apart, each answered
    for ref, words in identity.ROLE_TAPS.items():
        env.app.state.llm = ScriptLLM(say("Noted."))
        await dispatch(env.app, typed(f"r-{ref}", button=f"role:{ref}"))
        assert (await person(env))["role"] == ref
        assert any(words in str(m.get("content")) for m in env.app.state.llm.seen[0] if m["role"] == "user")


async def test_two_role_taps_in_one_second_get_one_answer(env):
    env.app.state.llm = ScriptLLM(say("Got it, what kind of work?"), say("should not run"))
    await dispatch(env.app, typed("d1", button="role:job"))
    await dispatch(env.app, typed("d2", button="role:business"))
    assert len(env.app.state.llm.seen) == 1 and (await person(env))["role"] == "business"
    assert len([m for m in said_to(env, OWNER) if m.get("type") == "text"]) == 1


async def test_a_tap_that_is_not_one_of_the_three_changes_nothing(env):
    env.app.state.llm = ScriptLLM(say("should not run"))
    await dispatch(env.app, typed("t9", button="role:astronaut"))
    assert (await person(env))["role"] == "" and not env.app.state.llm.seen


async def test_the_operator_numbers_show_how_each_way_in_turned_into_a_first_message(env):
    async with env.pool.connection() as c:
        await c.execute("UPDATE tenants SET limits_exempt = true WHERE name = 'Other'")     # the fixture's second shop: not under test
        await c.execute("UPDATE tenants SET joined_with_code = 'SMA-TEST22' WHERE id = %s", (env.t.id,))
    await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", "hello")
    await tenants.create(env.pool, name="Waited", owner_phone="919000000055")        # approved from the waitlist, never wrote
    tg = await tenants.create(env.pool, name="OnTelegram", owner_phone="tg777")
    await chatlog.record(env.pool, tg.id, "telegram", "owner", "hi")
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    routes = {r["route"]: r for r in out["by_route"]}
    assert (routes["invite"]["joined"], routes["invite"]["wrote"], routes["invite"]["wrote_rate"]) == (1, 1, 1.0)
    assert (routes["waitlist_or_open"]["joined"], routes["waitlist_or_open"]["wrote"], routes["waitlist_or_open"]["wrote_rate"]) == (1, 0, 0.0)
    assert (routes["telegram"]["joined"], routes["telegram"]["wrote"]) == (1, 1)


async def test_staff_are_left_out_of_the_way_in_numbers(env):
    async with env.pool.connection() as c:
        await c.execute("UPDATE tenants SET limits_exempt = true")                          # every account in the fixture is staff
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    assert out["by_route"] == []
