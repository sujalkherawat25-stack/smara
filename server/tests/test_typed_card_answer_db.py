"""13 Dec 2026: the daily job hunt stopped on a card; the person typed "Yes" under it. A new conversation started that knew
nothing of the hunt, pressed the button itself and asked what to look for, while the hunt waited six more hours. A plain yes or
no typed right under a card now is that card's tap, and every new run is told which cards still wait."""
from test_agent_db import DEBTOR, OWNER, ScriptLLM, call, env, one, owner, say  # noqa: F401

from src.agent import waiting_cards
from src.ingest.dispatch import dispatch

TEXT = "Namaste Ravi ji, INV-1 ka Rs 10,000 baaki hai."


async def _card(env, llm_after):
    async with env.pool.connection() as c:
        await c.execute("update parties set last_inbound_at = now() where id = %s", (env.pid,))
    llm = env.app.state.llm = ScriptLLM(lambda m: call("send_whatsapp_message", to=env.pid, text=TEXT), *llm_after)
    await dispatch(env.app, owner("c1", "Ravi ko reminder bhejo"))
    assert env.app.state.wa.to(DEBTOR) == []
    return llm, str((await one(env.pool, "select id from agent_sessions where status = 'WAITING_APPROVAL'"))["id"])


async def test_a_yes_typed_under_the_card_is_its_tap(env):
    llm, sid = await _card(env, [lambda m: say("Sent." if llm.last_tool_result()["sent"] else "Not sent.")])
    await dispatch(env.app, owner("c2", "Yes"))
    assert env.app.state.wa.to(DEBTOR)[0]["text"]["body"].endswith(TEXT)           # the step the card showed, done once
    assert env.app.state.wa.sent[-1]["text"]["body"] == "Sent."                   # by the run that asked, with what it knew
    assert (await one(env.pool, "select status from agent_sessions where id = %s", sid))["status"] == "DONE"
    assert (await one(env.pool, "select count(*) n from agent_sessions"))["n"] == 1   # no second conversation started


async def test_a_no_typed_under_the_card_turns_it_down(env):
    llm, sid = await _card(env, [lambda m: say("Okay, not sending.")])
    await dispatch(env.app, owner("c3", "nahi"))
    assert env.app.state.wa.to(DEBTOR) == []
    assert "rejected" in llm.last_tool_result()["error"]
    assert (await one(env.pool, "select count(*) n from agent_sessions"))["n"] == 1


async def test_a_yes_after_other_words_is_not_taken_as_the_tap(env):
    llm, sid = await _card(env, [say("Which reminder do you mean?"), say("Okay.")])
    await dispatch(env.app, owner("c4", "ruko, pehle amount check karo"))      # something else came between
    await dispatch(env.app, owner("c5", "yes"))
    assert env.app.state.wa.to(DEBTOR) == []                                       # only a tap answers it now
    assert (await one(env.pool, "select status from agent_sessions where id = %s", sid))["status"] == "WAITING_APPROVAL"
    note = await waiting_cards.note(env.pool, str(env.t.id))
    assert "Ravi" in note and "Do not do that step yourself" in note
