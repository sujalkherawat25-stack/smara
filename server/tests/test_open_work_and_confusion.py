"""Two slips seen in real chats (Dec 2026), fixed in the instructions every answer is written under:
  - "remind me for work pending" was answered "nothing noted, please restate everything" while the earlier chat showed an open request;
  - a person in exam prep said they did not understand a term and got a file nobody asked for and new quiz questions.
The model is not run here (the real-model scenarios are in evals/regression, run before a release); these tests hold what the
instructions say and that the earlier chat is in front of the model, under them. All names and chats are made up."""
import pytest
from test_agent_db import env  # noqa: F401

from evals.regression.scenarios import SCENARIOS
from src.agent.prompt import BASE, build_system


def flat(text: str) -> str:
    return " ".join(text.split())


# ---------------------------------------------------------------- the rules are in the instructions (no database)
def test_a_pending_work_request_is_answered_from_the_open_requests_in_the_chat():
    rule = flat(BASE)
    assert "'What is pending', 'remind me for work pending'" in rule
    assert "first read the open requests in the earlier chats below" in rule and "a detail you are waiting on" in rule
    assert "with a reminder for it if they want one" in rule
    assert "Never say nothing is noted while one is open there" in rule


def test_someone_who_does_not_understand_is_answered_before_anything_new():
    rule = flat(BASE)
    assert "They do not understand, or were never taught it" in rule
    assert "explain that one thing in simpler words with one small example first" in rule
    assert "No new question, quiz or file until it is clear" in rule
    assert "Tired, stressed or anxious: short, calm, one thing at a time" in rule


def test_no_file_is_made_that_nobody_asked_for():
    rule = flat(BASE)
    assert "No file unless they asked for one" in rule
    assert "A long answer of theirs or a pause is not a request for a file" in rule
    assert "the writing is for a report or paper they will submit" in rule          # the one other case, kept as it was
    assert "never start things nobody asked for" in rule.lower()


def test_only_the_changing_part_is_a_template():
    """NOW is filled with str.format; BASE is not, so that it is the same text (and cached by the provider) for everyone."""
    from src.agent.prompt import NOW
    text = NOW.format(shop="Asha", now="Mon 7 Dec 10:00", ledger="No ledger.", pc_hint="")
    assert "Asha" in text and "{" not in text
    assert not any(slot in BASE for slot in ("{now}", "{shop}", "{ledger}", "{pc_hint}"))


def test_the_new_scenarios_are_in_the_regression_suite_with_made_up_data():
    named = {s.name: s for s in SCENARIOS}
    pending = named["pending_work_named_back"]
    assert [s.text for s in pending.steps] == ["remind me for work pending"]
    assert [r for r, _ in pending.history] == ["owner", "smara", "smara"]          # the ask, Smara's answer, Smara's own follow-up
    assert not pending.known_gap and any(x.hard for x in pending.checks)
    for name in ("confused_gets_an_explanation_first", "not_taught_and_tired"):
        s = named[name]
        assert s.area == "teaching" and s.known_role == "student" and not s.known_gap
        assert any(x.hard and "file" in x.name for x in s.checks), name              # no file is a hard check
        assert any(x.hard and "explains" in x.name for x in s.checks), name


# ---------------------------------------------------------------- what the model reads (database)
async def _chat(env, hours_ago: int, role: str, text: str) -> None:
    async with env.pool.connection() as c:
        await c.execute("""INSERT INTO chat_messages (tenant_id, channel, role, content, created_at)
                           VALUES (%s, 'whatsapp', %s, %s, now() - %s * interval '1 hour')""", (env.t.id, role, text, hours_ago))


async def test_the_open_request_and_smaras_own_follow_up_are_in_the_instructions_under_the_rule(env):
    class NoMemory:
        async def resolve(self, **kw):
            return {"resolution": {"state_card": ""}}
    env.app.state.continuum = NoMemory()
    await _chat(env, 30, "owner", "Can you file my return for this year? I run a small stationery shop.")
    await _chat(env, 30, "smara", "I can prepare the figures, but I cannot file on the portal. Which period is it for?")
    await _chat(env, 3, "smara", "Good morning! Checking on the return you asked about: which period is it for?")
    tenant = await __import__("src.tenants", fromlist=["x"]).by_id(env.pool, env.t.id)
    system = await build_system(env.app, tenant, "TRUSTED", None, query="remind me for work pending")
    rule = system.index("first read the open requests in the earlier chats below")
    chat = system.index("Earlier chats with the owner on Telegram and WhatsApp")
    assert rule < chat
    assert system.index("Can you file my return for this year?") > chat
    assert system.index("Checking on the return you asked about") > chat
    assert "Which period is it for?" in system


@pytest.mark.parametrize("trust", ["UNTRUSTED", "SYSTEM"])
async def test_customer_and_scheduled_runs_do_not_get_the_owners_chat(env, trust):
    """The rule points at the owner's earlier chats; a customer's or a scheduled session never reads them."""
    await _chat(env, 3, "owner", "Can you file my return for this year?")
    tenant = await __import__("src.tenants", fromlist=["x"]).by_id(env.pool, env.t.id)
    system = await build_system(env.app, tenant, trust, None, query="remind me for work pending")
    assert "Can you file my return for this year?" not in system
