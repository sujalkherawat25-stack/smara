"""Two things a tester reported: 'what can you do' got a general answer before joining and an accounts-heavy one after,
and a reminder read 'Remind the owner to call mom'. No model is needed: the texts are fixed, and the model is scripted."""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from test_agent_db import ScriptLLM, call, env, one, owner, say  # noqa: F401
from test_agent_v2_db import NIGHT
from test_launch_readiness_db import bodies, settings, sql

from src import clock, identity
from src.agent import extras, reminder_text
from src.agent.policy import SessionCtx, delete_card
from src.agent.prompt import NEWCOMER_MESSAGES, build_system, newcomer_block
from src.agent.tools import TOOLS
from src.ingest import onboarding, owner_flow, telegram_onboarding
from src.ingest.dispatch import dispatch
from src.ingest.payload import InboundMessage
from src.loop import tasks
from src.loop.scheduler import IST

STRANGER = "919000000077"


# ------------------------------------------------------------------------------------------------- one description (no DB)
def test_the_same_description_before_and_after_joining():
    for text in (onboarding.INVITE_ONLY, telegram_onboarding.NOT_INVITED, owner_flow.HELP):
        assert identity.ABOUT in text
    welcome = onboarding.welcome_done("Asha")          # the welcome is now a short hello that asks about them (17 Dec 2026)
    assert "I'm Smara" in welcome and identity.CAN_DO not in welcome
    assert identity.ABOUT in identity.prompt_block()


def test_the_description_is_of_a_general_agent_not_an_accounts_bot():
    for word in ("GST", "Tally", "ledger", "invoice", "dues", "account", "payment", "customer", "baaki"):
        assert word.lower() not in identity.ABOUT.lower(), word
    assert "studies" in identity.ABOUT and "business" in identity.ABOUT
    # the help message no longer pitches bookkeeping examples; the Tally commands stay, for those who keep accounts
    assert "Ravi" not in owner_flow.HELP and "GST" not in owner_flow.HELP and "if you keep accounts" in owner_flow.HELP
    assert len(owner_flow.HELP) < 1600 and len(onboarding.INVITE_ONLY) < 1000


def test_the_model_is_told_to_tailor_only_from_what_the_person_said():
    block = " ".join(identity.prompt_block().split())
    assert "Tailor it ONLY with what this person has said about themselves" in block
    assert "never present yourself as an accounts, GST or collections assistant" in block
    assert "follow 'Who you are' above" in " ".join(newcomer_block(1).split())


# ------------------------------------------------------------------------------------------------- reminder words (no DB)
@pytest.mark.parametrize("saved, read", [
    ("Remind the owner to call mom", "call mom"),
    ("remind owner to call mom.", "call mom."),
    ("Please remind the user to pay the rent", "pay the rent"),
    ("Remind the owner about the GST filing", "the GST filing"),
    ("Remind the owner that the rent is due", "the rent is due"),
    ("Remind the owner: call mom", "call mom"),
    ("Remind the owner it's time to take medicine", "it's time to take medicine"),
    ("Nudge the owner to drink water", "drink water"),
    ("Send the owner a reminder to call mom", "call mom"),
    ("Reminder for the owner: call mom", "call mom"),
    ("Remind the owner to mummy ko call karna", "mummy ko call karna"),
    ("Owner ko yaad dilana ki mummy ko call karna hai", "mummy ko call karna hai"),
    ("Owner ko yaad dilao: mummy ko call karo", "mummy ko call karo"),
    ("Owner ko mummy ko call karne ki yaad dilana", "mummy ko call karna"),
    ("owner ko bijli bill ke baare mein yaad dilayein.", "bijli bill"),
    ("Yaad dilana owner ko ki dawai leni hai", "dawai leni hai"),
    ("Owner ko remind karo ki dawai leni hai", "dawai leni hai"),
    ("Owner ko dawai lene ke liye remind karein", "dawai lena"),
    ("मालिक को याद दिलाएं कि माँ को फ़ोन करना है", "माँ को फ़ोन करना है"),
    ("ओनर को माँ को कॉल करने की याद दिलाएं।", "माँ को कॉल करना"),
    ("ओनर को रिमाइंड करें: दवाई लेनी है", "दवाई लेनी है"),
])
def test_the_internal_wording_is_removed(saved, read):
    assert reminder_text.for_reader(saved) == read
    assert reminder_text.for_reader(read) == read                       # cleaning twice changes nothing


@pytest.mark.parametrize("note", [
    "call mom",
    "mummy ko call karna",
    "माँ को फ़ोन करना",
    "Remind me to call mom",
    "Remind the shop owner to send the keys",
    "Remind the owner of the flat about the deposit",
    "Ravi ko yaad dilana ki payment karna hai",
    "Check if Ravi paid, and remind the owner to chase him if not",
    "Ask the owner whether the filing is done",
    "Remind the owner today",
])
def test_other_notes_are_left_as_written(note):
    assert reminder_text.for_reader(note) == note


def test_the_tool_tells_the_model_how_to_word_a_reminder():
    described = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == "schedule_followup")
    assert "never write 'remind the owner to'" in described and "in their language" in described


# ------------------------------------------------------------------------------------------------- end to end (database)
def asks(wamid, text, sender=STRANGER):
    return InboundMessage(wamid=wamid, sender=sender, kind="text", text=text)


async def test_what_can_you_do_before_and_after_joining(env):
    env.app.state.llm = ScriptLLM()
    await dispatch(env.app, asks("w1", "what can you do"))
    before = bodies(env, STRANGER)[0]
    assert identity.ABOUT in before and "waitlist" in before and env.app.state.llm.seen == []

    await dispatch(env.app, owner("w2", "help"))
    assert identity.ABOUT in bodies(env)[-1]

    # asked in their own words, long after joining: the instructions the model gets carry the very same description
    for n in range(NEWCOMER_MESSAGES + 1):
        await sql(env, "insert into chat_messages (tenant_id, role, channel, content) values (%s, 'owner', 'whatsapp', %s)",
                  env.t.id, f"message {n}")
    system = await build_system(env.app, env.t, "TRUSTED", query="what can you do")
    assert identity.prompt_block() in system and "This person is new to you" not in system
    if "\nSkills (call load_skill" in system:
        assert system.index("Who you are, when they ask") > system.index("\nSkills (call load_skill")
    for trust in ("UNTRUSTED", "SYSTEM"):                                  # nobody asks these runs who Smara is
        assert "Who you are, when they ask" not in await build_system(env.app, env.t, trust)


async def pending(env):
    return await one(env.pool, "select id, payload from agent_tasks where status = 'PENDING' order by run_at limit 1")


async def test_a_reminder_is_saved_listed_and_delivered_in_plain_words(env, monkeypatch):
    env.app.state.settings = NIGHT
    now = datetime(2026, 11, 4, 11, 0, tzinfo=IST)
    monkeypatch.setattr(clock, "now", lambda: now)
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    r = await extras.schedule_followup(env.app, ctx, {"instruction": "Remind the owner to call mom", "at_ist": "2026-11-04 15:30"})
    assert (await pending(env))["payload"]["instruction"] == "call mom"
    assert (await extras.list_followups(env.app, ctx, {}))["pending"][0]["what"] == "call mom"
    again = await extras.schedule_followup(env.app, ctx, {"instruction": "call mom", "at_ist": "2026-11-04 15:30"})
    assert again["already_scheduled"] and again["task_id"] == r["task_id"]         # a short note is still not doubled
    other = await extras.schedule_followup(env.app, ctx, {"instruction": "call dad", "at_ist": "2026-11-04 15:30"})
    assert not other.get("already_scheduled")


async def old_reminder(env, instruction, said="", **extra):
    """A row as it was saved before this fix."""
    await sql(env, "insert into agent_tasks (tenant_id, run_at, kind, payload) values (%s, now() - interval '1 minute', 'followup', %s::jsonb)",
              env.t.id, json.dumps({"instruction": instruction, "owner_said": said, **extra}))


async def test_a_reminder_saved_earlier_is_listed_and_shown_for_deletion_in_plain_words(env):
    await old_reminder(env, "Owner ko mummy ko call karne ki yaad dilana")
    ctx = SessionCtx(str(uuid4()), env.t.id, "TRUSTED")
    listed = (await extras.list_followups(env.app, ctx, {}))["pending"][0]
    assert listed["what"] == "mummy ko call karna"
    from src.agent import actions
    args = {"task_id": listed["task_id"]}
    assert await actions.validate_gated(env.app, ctx, "cancel_followup", args) is None
    card = delete_card("cancel_followup", args)
    assert "mummy ko call karna" in card and "owner" not in card.lower()


async def test_a_reminder_saved_earlier_fires_in_plain_words_and_repeats_clean(env):
    await old_reminder(env, "Remind the owner to call mom", recur={"every": "daily", "day": 1})
    env.app.state.llm = ScriptLLM(call("send_whatsapp_message", to="owner", text="Reminder: call mom"), say("sent"))
    assert await tasks.run_due(env.app, datetime.now(timezone.utc)) == 1
    asked = env.app.state.llm.seen[0][-1]["content"]
    assert "What it says:\ncall mom\n[end of what it says]" in asked and "Remind the owner to call mom" not in asked
    assert "Reminder: call mom" in bodies(env)[-1]
    assert (await pending(env))["payload"]["instruction"] == "call mom"             # the next day's copy is clean in the database


async def test_a_reminder_saved_earlier_arrives_in_plain_words_without_the_model(env):
    settings(env, owner_daily_tokens=100)
    await sql(env, "insert into llm_usage (tenant_id, model, total_tokens) values (%s, 'm', 500)", env.t.id)
    await old_reminder(env, "Remind the owner to water the plants")
    env.app.state.llm = ScriptLLM()
    assert await tasks.run_due(env.app, datetime.now(timezone.utc)) == 1
    assert "“water the plants”" in bodies(env)[-1] and "owner" not in bodies(env)[-1].lower()
