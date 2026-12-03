"""A report tool's question must be answered by the owner before the model passes the answer back (columns=, owner_confirmed=,
every_vendor_has_pan=). Seen live: the owner's own request crossed with the question two seconds later, and the model took it as a yes."""
import json

from src.agent.answers import is_answer, unanswered

QUESTION = {"question": "In sales.xlsx I could not tell which column is the invoice number.",
            "columns_in_file": ["A: (no name) (e.g. KH/26-27/00130, KH/26-27/00131)", "B: Bill Date (e.g. 2026-07-01)", "C: Party (e.g. Sunrise)"],
            "understood_columns": {"date": "Bill Date (column B)", "party": "Party (column C)"}}


def convo(*owner_after, tool="audit_gst_register", result=QUESTION):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "[The owner attached a file: file_ref=local:x:sales.xlsx]"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": tool, "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": json.dumps(result)},
            {"role": "assistant", "content": "Is the invoice number the first column (no header, like KH/26-27/00130)? Reply yes, or tell me the column."}]
    return msgs + [{"role": "user", "content": t} for t in owner_after]


def test_the_crossed_request_is_not_an_answer_and_the_question_goes_back():
    back = unanswered(convo("Check this sales register for gst mistake"), "audit_gst_register", {"file_ref": "x", "columns": {"invoice": "A"}})
    assert back["question"] == QUESTION["question"] and "has not answered" in back["not_answered"]
    assert "Check this sales register" in back["not_answered"] and back["columns_in_file"] == QUESTION["columns_in_file"]


def test_a_real_answer_lets_the_call_run():
    for said in ("yes", "Yess", "haan", "haan wahi", "A", "column A", "the first one", "B mein invoice hai", "nahi, C hai",
                 "the one with KH/26-27/00130", "ok go ahead", "I think so"):
        assert unanswered(convo(said), "audit_gst_register", {"file_ref": "x", "columns": {"invoice": "A"}}) is None, said


def test_an_answer_in_an_earlier_message_after_the_question_counts():
    assert unanswered(convo("yes", "and also check the totals"), "audit_gst_register", {"columns": {"invoice": "A"}}) is None


def test_no_question_asked_means_the_owner_gave_it_up_front():
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "Column A is the bill number, audit this"}]
    assert unanswered(msgs, "audit_gst_register", {"columns": {"invoice": "A"}}) is None


def test_a_call_without_answers_is_never_held():
    assert unanswered(convo("Check this sales register"), "audit_gst_register", {"file_ref": "x", "report": True}) is None
    assert unanswered(convo("Check this"), "audit_gst_register", {"file_ref": "x", "owner_confirmed": False}) is None


def test_the_question_is_matched_to_the_tool_that_asked():
    # gst_reconcile asked; an audit_gst_register call with columns is not held by gst's question
    assert unanswered(convo("Check it", tool="gst_reconcile"), "audit_gst_register", {"columns": {"invoice": "A"}}) is None
    held = unanswered(convo("Check it", tool="gst_reconcile"), "gst_reconcile", {"books_columns": {"invoice": "A"}})
    assert held and held["question"] == QUESTION["question"]


def test_a_doubt_needs_a_yes_too():
    doubt = {"question": "Invalid GSTIN: 11 of 12 rows. A check failing on most rows usually means a column was read wrongly."}
    assert unanswered(convo("do it", result=doubt), "audit_gst_register", {"owner_confirmed": True})
    assert unanswered(convo("haan file sahi hai", result=doubt), "audit_gst_register", {"owner_confirmed": True}) is None


def test_ordinary_words_are_not_taken_as_an_answer():
    for said in ("Check this sales register for gst mistake", "check it please", "do it", "I want this checked now"):
        assert not is_answer(said, QUESTION), said
