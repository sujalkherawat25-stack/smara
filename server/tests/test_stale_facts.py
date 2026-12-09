"""A repeating task's saved words are not where facts about the person live (see test_stale_facts_db)."""
from src.agent import due_run
from src.agent.tools import TOOLS


def test_a_repeating_task_says_its_saved_facts_may_be_out_of_date():
    text = due_run.build("Daily job hunt. She has 13 merged PRs.", "", "Wed 9 Dec, 9:30 AM")
    assert "were true when it was saved" in text and "use the newer value" in text
    assert due_run.parse(text)["instruction"] == "Daily job hunt. She has 13 merged PRs."


def test_the_schedule_tool_keeps_facts_about_the_person_out_of_the_saved_words():
    desc = next(t["function"]["description"] for t in TOOLS if t["function"]["name"] == "schedule_followup")
    assert "not facts about the person" in desc and "reads them fresh from your notes" in desc
