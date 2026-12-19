"""Which typed words stop a task on the owner's PC, and how long texts are cut for the chat."""
from src.agent_loop import _detail
from src.bridge.pc_tasks import STOP_WORDS, clip


def test_short_stop_and_deny_messages_count():
    for text in ("stop", "Stop it niw", "I deny it", "deny", "cancel it", "please stop", "STOP NOW!", "bro stop it",
                 "ruko", "band karo", "rok do", "okay stop", "no, stop it", "cancel the task", "stop the pc task",
                 "stop it on my laptop"):
        assert STOP_WORDS.match(text), text


def test_other_messages_with_stop_words_do_not():
    for text in ("stop the reminder for Ravi", "don't stop", "Okay so sent it as task to smara desktop", "deny the refund to Ravi",
                 "how do I cancel my GST registration", "stopwatch", "cancelled", "can you stop by the bank"):
        assert not STOP_WORDS.match(text), text


def test_a_quoted_task_is_cut_at_a_word():
    task = 'Open the browser and find cinema halls in Bengaluru showing "Avengers: Doomsday" with tickets under Rs 1,000'
    out = clip(task, 60)
    assert out.endswith("…") and len(out) <= 60 and not out[:-1].endswith(("ticke", " "))
    assert clip("short task", 60) == "short task"


def test_the_progress_note_never_ends_on_half_a_question():
    out = _detail("web_search", {"query": "Find cinema showtimes in Bangalore (Bengaluru) for Avengers Doomsday on Saturday"})
    assert out.endswith("…") and not out.endswith("for.") and len(out) <= 61
    assert _detail("web_search", {"query": "GST rate on tea"}) == "GST rate on tea"
