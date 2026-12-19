"""The next-step suggestion and the offer to remember a task asked for again, end to end with the database: what the model is
told, how the limits are kept, and the 'suggestions off' command. All names are made up."""
from test_agent_db import OWNER, ScriptLLM, env, one, say  # noqa: F401
from test_agent_db import owner as typed

from src import chatlog, prefs
from src.agent import skills
from src.agent.policy import SessionCtx
from src.ingest.dispatch import dispatch

OFFER = "They asked for something like this before"


async def person(env):
    return await prefs.get(env.pool, env.t.id)


async def wrote(env, n):
    for i in range(n):
        await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", f"message {i}")


async def asked_before(env, text, hours_ago):
    async with env.pool.connection() as c:
        await c.execute("""INSERT INTO chat_messages (tenant_id, channel, role, content, created_at)
                           VALUES (%s, 'whatsapp', 'owner', %s, now() - make_interval(hours => %s))""",
                        (env.t.id, text, hours_ago))


async def system_for(env, wamid, text):
    env.app.state.llm = ScriptLLM(say("Done."))
    await dispatch(env.app, typed(wamid, text))
    return env.app.state.llm.seen[0][0]["content"]


async def test_an_earlier_ask_is_found_only_when_it_is_really_the_same_work_and_not_from_just_now(env):
    await asked_before(env, "Make a clean dues list from the ledger photo for Sharma Traders", 48)
    found = await chatlog.earlier_ask(env.pool, env.t.id, "make the dues list from this ledger photo again")
    assert found and "dues list" in found["text"]
    assert await chatlog.earlier_ask(env.pool, env.t.id, "thanks ok") is None                  # too few words to be a task
    assert await chatlog.earlier_ask(env.pool, env.t.id, "write a poem about monsoon rain clouds") is None
    await asked_before(env, "Compare flight fares Jaipur Mumbai next Friday", 1)              # an hour ago: the same work going on
    assert await chatlog.earlier_ask(env.pool, env.t.id, "compare flight fares Jaipur Mumbai Friday") is None


async def test_a_task_asked_for_again_brings_one_offer_and_not_another_for_days(env):
    await wrote(env, prefs.BRIEF_AFTER)
    await asked_before(env, "Make a clean dues list from the ledger photo for Sharma Traders", 72)
    system = await system_for(env, "r1", "make the dues list from this ledger photo again")
    assert OFFER in system and "dues list" in system
    assert prefs.SUGGEST not in system                                                       # one thing offered at a time
    p = await person(env)
    assert p["skill_offers"] == 1 and p["skill_offer_at"] is not None
    assert OFFER not in await system_for(env, "r2", "make the dues list from this ledger photo once more")


async def test_saving_what_was_offered_makes_later_offers_welcome_again(env):
    await prefs.put_flags(env.pool, env.t.id, skill_offered=True)
    await prefs.put_flags(env.pool, env.t.id, skill_offered=True)
    assert (await person(env))["skill_offers"] == 2
    ctx = SessionCtx(id="s", tenant_id=env.t.id, trust="TRUSTED")
    out = await skills.save_skill(env.app, ctx, {"name": "dues-list", "description": "When they send a ledger photo for dues",
                                                  "instructions": "Read the photo, list each customer and amount, total it, make an Excel."})
    assert out["saved"] and (await person(env))["skill_offers"] == 0


async def test_one_next_step_is_allowed_after_a_few_messages_and_then_only_every_few(env):
    await wrote(env, prefs.BRIEF_AFTER - 2)
    assert prefs.SUGGEST not in await system_for(env, "s0", "Explain compound interest simply")       # message 2: too early
    tasks = ["Write a cover letter for a data analyst job", "Plan my week of exam revision", "Compare three laptops under 50000",
             "Summarise this article on rainfall", "Draft a leave application for Monday"]
    allowed = [prefs.SUGGEST in await system_for(env, f"s{i}", t) for i, t in enumerate(tasks, 1)]
    assert allowed == [True] + [False] * (prefs.SUGGEST_GAP - 1) + [True] + [False] * (len(tasks) - prefs.SUGGEST_GAP - 1)
    assert (await person(env))["suggest_at"] == prefs.BRIEF_AFTER + prefs.SUGGEST_GAP


async def test_suggestions_off_stops_them_and_on_brings_them_back(env):
    await wrote(env, 10)
    env.app.state.llm = ScriptLLM()
    await dispatch(env.app, typed("c1", "suggestions off"))
    assert (await person(env))["suggest"] is False and not env.app.state.llm.seen               # answered without the model
    assert env.app.state.wa.sent[-1]["text"]["body"] == prefs.SAID_SUGGEST_OFF
    assert prefs.SUGGEST not in await system_for(env, "c2", "Make a study plan for my exams next month")
    await dispatch(env.app, typed("c3", "suggestions on"))
    assert (await person(env))["suggest"] is True
    assert env.app.state.wa.sent[-1]["text"]["body"] == prefs.SAID_SUGGEST_ON


async def test_the_limits_do_not_touch_the_language_or_who_they_are(env):
    await prefs.put(env.pool, env.t.id, language="hindi", length="short")
    await prefs.put_person(env.pool, env.t.id, role="student", confirmed=True)
    await prefs.put_flags(env.pool, env.t.id, suggest=False, suggest_at=7, skill_offered=True)
    p = await person(env)
    assert (p["language"], p["length"], p["role"], p["role_confirmed"]) == ("hindi", "short", "student", True)
    assert (p["suggest"], p["suggest_at"], p["skill_offers"]) == (False, 7, 1)
