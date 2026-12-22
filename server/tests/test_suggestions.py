"""One next step after a finished task, and the offer to remember how a task was done: when each may come, and that the code,
not the model's memory, decides it. No database."""
import pathlib
from datetime import timedelta

from src import clock, identity, limits, prefs
from src.agent import skills


def person(**kw):
    return {**prefs.DEFAULT, **kw}


def test_a_suggestion_waits_for_a_few_messages_and_then_may_come_when_it_helps():
    assert not prefs.suggest_due(person(), None)                          # a scheduled run: never
    assert not prefs.suggest_due(person(), prefs.BRIEF_AFTER - 1)          # the first messages: the welcome said enough
    assert prefs.suggest_due(person(), prefs.BRIEF_AFTER)
    n = 10
    assert not prefs.suggest_due(person(suggest_at=n), n)                 # just allowed: not again in the next answers
    assert not prefs.suggest_due(person(suggest_at=n), n + prefs.SUGGEST_GAP - 1)
    assert prefs.suggest_due(person(suggest_at=n), n + prefs.SUGGEST_GAP)


def test_suggestions_off_stops_them_and_the_brief_is_never_in_the_same_answer():
    assert not prefs.suggest_due(person(suggest=False), 20)
    due_brief = person(role="student", role_confirmed=True, brief_offered=False)
    assert prefs.brief_due(due_brief, 5) and not prefs.suggest_due(due_brief, 5)


def test_the_suggestion_line_is_in_the_instructions_only_when_allowed():
    assert prefs.SUGGEST in prefs.prompt_block(person(), "make my cv", 5, suggest=True)
    assert prefs.SUGGEST not in prefs.prompt_block(person(), "make my cv", 5)
    for rule in ("Exactly one", "never 'A or B'", "personal or emotional", "declined or ignored", "already set up (a reminder, a plan)", "before they say yes"):
        assert rule in prefs.SUGGEST


def test_someone_who_turned_suggestions_off_gets_no_offer_at_all():
    off = prefs.prompt_block(person(suggest=False), "make my cv", 9)
    assert prefs.NO_SUGGEST in off and prefs.SUGGEST not in off
    assert prefs.NO_SUGGEST not in prefs.prompt_block(person(), "make my cv", 9)


def test_the_offer_to_remember_comes_rarely_and_stops_after_a_few_never_taken():
    now = clock.now()
    assert prefs.skill_offer_due(person(), now)
    assert not prefs.skill_offer_due(person(skill_offer_at=now - timedelta(days=1), skill_offers=1), now)
    assert prefs.skill_offer_due(person(skill_offer_at=now - timedelta(days=prefs.SKILL_OFFER_DAYS), skill_offers=1), now)
    assert not prefs.skill_offer_due(person(skill_offer_at=now - timedelta(days=30), skill_offers=prefs.SKILL_OFFERS_MAX), now)


def test_the_offer_names_the_earlier_ask_and_offers_a_schedule_or_remembering_never_both():
    text = prefs.skill_offer("02 Dec 10:15", "make the dues list from this sheet")
    assert "02 Dec 10:15" in text and "make the dues list from this sheet" in text
    assert "schedule_followup" in text and "save_skill" in text and "Only one of the two" in text
    assert "do not call it a 'skill'" in text and "only after a yes" in text


def test_the_model_is_no_longer_left_to_offer_skills_by_itself():
    src = pathlib.Path(prompt_path()).read_text(encoding="utf-8")
    assert "Is tareeke ko skill bana doon" not in src and "end your answer with ONE short line offering it" not in src
    from src.agent.tools import TOOLS
    save = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == "save_skill")
    assert "remember how you did this" in save                             # asking for it still works


def prompt_path():
    from src.agent import prompt
    return prompt.__file__


def test_suggestions_off_is_a_free_command_and_smara_knows_it():
    for cmd in ("suggestions off", "suggestions on", "tips off"):
        assert cmd in limits.FREE_COMMANDS
    assert "suggestions off" in identity.COMMANDS


def test_the_skills_command_speaks_plainly_to_anyone():
    empty = skills.summary({})
    assert "Nothing saved yet" in empty and "remember how you did this" in empty and "shop" not in empty
