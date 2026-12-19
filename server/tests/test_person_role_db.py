"""Who the person is, saved and used: the tool, the confirmation, the one-time offer of a brief, the follow-up writer and the
operator numbers by role. All names are made up."""
import pytest
from test_agent_db import ScriptLLM, call, env, one, say  # noqa: F401
from test_agent_db import owner as typed

from src import chatlog, ops_summary, prefs
from src.agent.policy import SessionCtx
from src.ingest.dispatch import dispatch
from src.loop import checkin


def ctx(env, trust="TRUSTED"):
    return SessionCtx(id="s", tenant_id=env.t.id, trust=trust)


async def person(env):
    return await prefs.get(env.pool, env.t.id)


async def test_a_new_person_has_no_role_and_the_language_choice_keeps_it_that_way(env):
    p = await person(env)
    assert p["role"] == "" and p["about"] == "" and not p["role_confirmed"]
    await prefs.put(env.pool, env.t.id, language="hindi")
    assert (await person(env))["role"] == ""


async def test_saving_the_role_keeps_the_language_and_the_language_keeps_the_role(env):
    await prefs.put(env.pool, env.t.id, language="hindi", length="short")
    await prefs.put_person(env.pool, env.t.id, role="Job Seeker", about="  data analyst roles   in Pune ")
    await prefs.put(env.pool, env.t.id, note="amounts in lakh")
    p = await person(env)
    assert (p["role"], p["about"], p["language"], p["length"], p["note"]) == ("job_seeker", "data analyst roles in Pune", "hindi",
                                                                             "short", "amounts in lakh")


async def test_everyday_names_for_a_role_are_understood_and_an_unknown_one_is_refused(env):
    for said, role in (("LIC agent", "insurance_agent"), ("accountant", "ca"), ("shopkeeper", "business"), ("jobseeker", "job_seeker")):
        assert (await prefs.put_person(env.pool, env.t.id, role=said))["role"] == role
    with pytest.raises(ValueError):
        await prefs.put_person(env.pool, env.t.id, role="astronaut")
    assert (await person(env))["role"] == "job_seeker"


async def test_a_changed_role_must_be_confirmed_again_and_may_be_offered_its_own_brief(env):
    await prefs.put_person(env.pool, env.t.id, role="student", confirmed=True, brief_offered=True)
    p = await prefs.put_person(env.pool, env.t.id, role="student", about="BCom")
    assert p["role_confirmed"] and p["brief_offered"]                      # same role: nothing is reset
    p = await prefs.put_person(env.pool, env.t.id, role="job")
    assert not p["role_confirmed"] and not p["brief_offered"]


async def wrote(env, n):
    for i in range(n):
        await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", f"message {i}")


async def test_the_role_is_a_guess_until_they_agree_then_one_brief_is_offered_once(env):
    await wrote(env, prefs.BRIEF_AFTER)
    first = await prefs.set_about_person(env.app, ctx(env), {"role": "insurance_agent", "about": "LIC agent, about 150 clients"})
    assert first["saved"] and first["confirmed"] is False and "say how you see them" in first["note_for_you"]
    agreed = await prefs.set_about_person(env.app, ctx(env), {"confirmed": True})
    assert agreed["confirmed"] is True and "renewals and premiums" in agreed["note_for_you"] and "yes" in agreed["note_for_you"]
    again = await prefs.set_about_person(env.app, ctx(env), {"confirmed": True})
    assert "note_for_you" not in again                                     # offered once, never again
    assert (await person(env))["brief_offered"] is True


async def test_no_brief_is_offered_to_someone_who_has_hardly_started(env):
    await wrote(env, prefs.BRIEF_AFTER - 1)
    out = await prefs.set_about_person(env.app, ctx(env), {"role": "student", "confirmed": True})
    assert out["confirmed"] is True and "note_for_you" not in out and not (await person(env))["brief_offered"]
    await wrote(env, 1)                                                    # three messages in: now it is the time
    later = await prefs.set_about_person(env.app, ctx(env), {"confirmed": True})
    assert "study plan" in later["note_for_you"] and (await person(env))["brief_offered"] is True


async def test_the_instructions_offer_the_brief_once_to_someone_who_tapped_their_role(env):
    """A person who tapped 'Student' on the welcome never calls the tool; the instructions carry the offer instead."""
    await prefs.put_person(env.pool, env.t.id, role="student", confirmed=True)
    await wrote(env, prefs.BRIEF_AFTER - 2)
    async def system_for(wamid, text):
        env.app.state.llm = ScriptLLM(say("An answer."))
        await dispatch(env.app, typed(wamid, text))
        return env.app.state.llm.seen[0][0]["content"]
    assert "A regular message they may like" not in await system_for("b1", "Explain photosynthesis simply")    # message 2 of 3
    assert "A regular message they may like" in await system_for("b2", "And what is chlorophyll?")             # message 3
    assert (await person(env))["brief_offered"] is True
    assert "A regular message they may like" not in await system_for("b3", "Thanks")                            # never repeated


async def test_a_guess_that_was_never_confirmed_gets_no_brief_in_the_instructions(env):
    await prefs.put_person(env.pool, env.t.id, role="student")
    await wrote(env, 5)
    env.app.state.llm = ScriptLLM(say("Sure."))
    await dispatch(env.app, typed("g1", "Explain photosynthesis simply"))
    assert "A regular message they may like" not in env.app.state.llm.seen[0][0]["content"]
    assert not (await person(env))["brief_offered"]


async def test_a_role_with_no_brief_is_never_offered_one(env):
    out = await prefs.set_about_person(env.app, ctx(env), {"role": "exploring", "confirmed": True})
    assert out["confirmed"] is True and "note_for_you" not in out and not (await person(env))["brief_offered"]


async def test_bad_input_is_refused_and_nothing_is_saved(env):
    assert "error" in await prefs.set_about_person(env.app, ctx(env), {})
    assert "error" in await prefs.set_about_person(env.app, ctx(env), {"role": "astronaut"})
    assert "error" in await prefs.set_about_person(env.app, ctx(env), {"role": "student", "about": "see https://a.example"})
    assert (await person(env))["role"] == ""


async def test_the_model_saves_the_role_from_an_ordinary_task_and_the_next_run_is_told_who_they_are(env):
    env.app.state.llm = ScriptLLM(call("set_about_person", role="student", about="preparing for NIMCET", confirmed=False),
                                  say("Here is a 6-week plan. Main aapko NIMCET ki taiyaari karne wale student ki tarah dekh rahi hoon, sahi?"))
    await dispatch(env.app, typed("r1", "Make me a 6 week study plan for NIMCET"))
    p = await person(env)
    assert p["role"] == "student" and p["about"] == "preparing for NIMCET" and not p["role_confirmed"]
    env.app.state.llm = ScriptLLM(say("Great, noted."))
    await dispatch(env.app, typed("r2", "yes that's right"))
    first_run_system = env.app.state.llm.seen[0][0]["content"]
    assert "studying" in first_run_system and "preparing for NIMCET" in first_run_system and "not known yet" not in first_run_system


async def test_a_message_from_someone_else_cannot_say_who_the_owner_is(env):
    from src.agent import tools
    from src.agent.policy import pre_tool_use
    known = frozenset(t["function"]["name"] for t in tools.TOOLS)
    for trust in ("UNTRUSTED", "SYSTEM"):
        d = pre_tool_use(ctx(env, trust), "set_about_person", {"role": "business"}, known)
        assert d.verdict == "deny"
    assert (await person(env))["role"] == ""


async def test_the_follow_up_writer_is_told_who_they_are_and_not_when_it_is_unknown(env):
    await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", "Help me prepare for my LIC agent exam, I have 3 weeks")
    await chatlog.record(env.pool, env.t.id, "whatsapp", "smara", "Here is a 3 week plan. Want practice questions for week 1?")
    env.app.state.llm = ScriptLLM(say("Should I make the week 1 practice questions now?"))
    assert await checkin.compose(env.app, env.t.id)
    assert "Who they are" not in env.app.state.llm.seen[0][0]["content"]
    await prefs.put_person(env.pool, env.t.id, role="student", about="preparing for the IRDAI agent exam", confirmed=True)
    env.app.state.llm = ScriptLLM(say("Should I make the week 1 practice questions now?"))
    assert await checkin.compose(env.app, env.t.id)
    system = env.app.state.llm.seen[0][0]["content"]
    assert "Who they are: studying" in system and "IRDAI agent exam" in system and "never push a business topic" in system


async def test_the_operator_numbers_show_return_rate_and_cost_by_role(env):
    await prefs.put_person(env.pool, env.t.id, role="student", confirmed=True)
    await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", "hello")
    await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", "and again")
    async with env.pool.connection() as c:       # the second message came a day later: this person came back
        await c.execute("UPDATE chat_messages SET created_at = created_at - interval '1 day' WHERE content = 'hello'")
        await c.execute("""INSERT INTO llm_usage (tenant_id, model, prompt_tokens, completion_tokens, total_tokens, cached_tokens)
                           VALUES (%s, 'glm5.3', 1000000, 100000, 1100000, 900000)""", (env.t.id,))
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    row = next(r for r in out["by_role"] if r["role"] == "student")
    assert (row["accounts"], row["returned"], row["return_rate"]) == (1, 1, 1.0)
    assert row["cost_inr"] == pytest.approx(69.6, abs=0.01) and row["cost_per_account_inr"] == pytest.approx(69.6, abs=0.01)
    assert out["llm"]["cost_inr"] == pytest.approx(69.6, abs=0.01)
    account = next(a for a in out["accounts"] if a["name"] == "Shop")
    assert account["person_role"] == "student" and account["cost_inr"] == pytest.approx(69.6, abs=0.01)


async def test_accounts_that_never_wrote_and_staff_are_left_out_of_the_role_numbers(env):
    async with env.pool.connection() as c:
        await c.execute("UPDATE tenants SET limits_exempt = true WHERE id = %s", (env.t.id,))
    await chatlog.record(env.pool, env.t.id, "whatsapp", "owner", "hello")
    out = await ops_summary.build(env.pool, 30, {"ok": True})
    assert out["by_role"] == []
