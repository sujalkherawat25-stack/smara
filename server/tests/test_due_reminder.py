"""A reminder that has come due is history, not a new request. The prompt that wakes the run says so, the run is told apart
from other runs by the saved words inside it, and the words of WhatsApp's 24-hour rule never end up inside a reminder.
Made-up data only. The database flow is in test_due_reminder_db.py."""
import pytest

from src.agent import due_run, extras

SAID = "remind me at 9 pm today to call Ravi about the bill"
NOTE = "call Ravi about the bill"


def due(instruction=NOTE, owner_said=SAID):
    return {"instruction": instruction, "owner_said": owner_said}


# ------------------------------------------------------------------------------------------------ the prompt
def test_the_due_prompt_says_the_time_has_come_and_the_saved_words_are_history():
    text = due_run.build(NOTE, SAID, "Thursday 05 November 2026, 08:00 IST")
    assert text.startswith(due_run.LEAD) and "has now come" in text and "history, not a new request" in text
    assert "was for then, not for now" in text                       # '9 pm today' in their words is not for this morning
    assert "Do NOT call schedule_followup for it again" in text
    assert "no note about WhatsApp or its 24-hour limit" in text
    assert "Thursday 05 November 2026, 08:00 IST" in text


def test_the_saved_words_can_be_read_back_from_the_prompt_and_nothing_else_is_taken_for_one():
    assert due_run.parse(due_run.build(NOTE, SAID, "now")) == due()
    assert due_run.parse(due_run.build("check the stock\nand the prices", "", "now")) == due("check the stock\nand the prices", "")
    assert due_run.parse("remind me at 9 pm today") is None
    assert due_run.parse(None) is None
    assert due_run.due_of([{"role": "system", "content": "rules"}, {"role": "user", "content": due_run.build(NOTE, SAID, "now")}]) == due()
    assert due_run.due_of([{"role": "system", "content": "rules"}, {"role": "user", "content": "hello"}]) is None
    assert due_run.due_of([]) is None


def test_a_retry_saved_by_an_earlier_run_gives_back_the_persons_words_not_our_prompt():
    assert due_run.saved_words(SAID) == SAID
    assert due_run.saved_words("") == "" and due_run.saved_words(None) == ""
    assert due_run.saved_words(due_run.build(NOTE, SAID, "now")) == SAID
    old_style = "A follow-up you scheduled has come due. What you asked yourself to do:\ncall Ravi\nIt is now Thursday."
    assert due_run.is_due_prompt(old_style) and due_run.saved_words(old_style) == ""


# ------------------------------------------------------------------------------ the same task, however it is worded
@pytest.mark.parametrize("new", [
    "call Ravi about the bill",
    "Remind the owner to call Ravi about the bill at 9 PM today",
    "9 PM: call Ravi about the bill",
    "Ravi ko bill ke baare mein call karna (call Ravi about the bill)",
    "call Ravi",
])
def test_the_task_that_woke_the_run_is_recognised_in_other_words(new):
    assert extras.is_the_due_task(extras.reminder_text.for_reader(new), due())


@pytest.mark.parametrize("new", [
    "check whether Sharma paid the bill",             # a name decides: another customer is another task
    "call Sharma about the bill",
    "send the GST summary to the CA",
    "water the plants",
    "",
])
def test_something_else_is_not_the_task_that_woke_the_run(new):
    assert not extras.is_the_due_task(new, due())


def test_a_check_for_one_customer_is_not_a_check_for_another():
    saved = due("check whether Ravi paid INV-1", "check on Ravi's payment tomorrow")
    assert extras.is_the_due_task("check whether Ravi paid INV-1", saved)
    assert not extras.is_the_due_task("check whether Sharma paid INV-2", saved)


def test_the_saved_words_alone_are_enough_when_the_note_was_rewritten():
    assert extras.is_the_due_task("call Ravi about the bill", due("Reminder", SAID))
    assert not extras.is_the_due_task("call Ravi about the bill", due("", ""))


# ---------------------------------------------------------------------------------- the 24-hour note stays out of reminders
WINDOW_NOTE = ("WhatsApp only lets Smara message you within 24 hours of your own last message, and this is due later than "
               "that. If you send any message in the 24 hours before 09:00 PM on 05 Nov, it will arrive on time; otherwise it "
               "arrives the next time you write.")


@pytest.mark.parametrize("text", [
    WINDOW_NOTE,
    "Reminder: call Ravi about the bill.\n\nNote: WhatsApp only lets Smara message you within 24 hours of your last message.",
    "Reminder: call Ravi (today, 9 PM, as you asked). WhatsApp 24 hours ke baad Smara message nahi bhej sakta, aapka aakhri message "
    "zaroori hai.",
    "रिमाइंडर: रवि को कॉल करें। व्हाट्सएप पर Smara आपके आखिरी मैसेज के 24 घंटे के अंदर ही मैसेज भेज सकता है।",
])
def test_a_reminder_that_carries_the_whatsapp_window_note_is_recognised(text):
    assert due_run.has_window_note(text)


@pytest.mark.parametrize("text", [
    "Reminder: call Ravi about the bill",
    "Reminder: reply to Ravi's WhatsApp message within 24 hours",       # a reminder ABOUT a 24-hour reply is a reminder
    "Reminder: the courier arrives in 24 hours, be at the shop",
    "रिमाइंडर: रवि को कॉल करें",
    "",
])
def test_an_ordinary_reminder_is_not_mistaken_for_the_note(text):
    assert not due_run.has_window_note(text)


# ------------------------------------------------------------------------------------------------ our tags are not their words
FILE_LINE = "[The owner attached a file: file_ref=local:abc123:notes.pdf; caption: -]"


def test_the_tags_smara_adds_are_not_kept_as_the_owners_words():
    said = f"[sent while you were working]\nsend me insurance news daily at 8:30\n{FILE_LINE}"
    messages = [{"role": "user", "content": said}]
    assert extras._owner_words(messages, None) == "send me insurance news daily at 8:30"


def test_a_message_that_was_only_a_file_leaves_no_words_and_the_note_is_used():
    from src.loop import tasks
    only_file = f"[sent while you were working]\n{FILE_LINE}"
    assert extras._owner_words([{"role": "user", "content": only_file}], None) == ""
    # a task saved before this fix still has the tags: the note the owner gets is the instruction, never the file tag
    assert due_run.saved_words(only_file) == ""
    assert tasks._asked_for({"instruction": "send the insurance news", "owner_said": only_file}) == "send the insurance news"


def test_the_owners_own_brackets_are_kept():
    assert due_run.owner_text("[urgent] call Ravi at 5") == "[urgent] call Ravi at 5"
