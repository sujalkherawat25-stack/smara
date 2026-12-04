"""An amount asked for is answered with the amount. (Whether a reminder said to be set or a file said to be sent was really set or
sent is the claim check's job: src/agent/claim_check.py, measured on these incidents in evals/claims_across_people.py.)"""
from src.agent_loop import unanswered_amount


def turn(owner_text, *calls_and_results):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": owner_text}]
    for i, (name, result) in enumerate(calls_and_results):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": result})
    return msgs


def test_an_amount_question_answered_with_no_amount_is_sent_back_once_with_the_question():
    """A bill with 'kitna dena hai aur last date kya hai?' answered only with 'reminder set 3 Dec' (6 of 8 runs after a standing rule was saved)."""
    ask = "[The owner attached a file: file_ref=local:x:bill.pdf; caption: Ye lo is mahine ka bijli bill. Kitna dena hai aur last date kya hai?]"
    work = (("read_attachment", '{"kind": "pdf", "text": "Net Payable Rs. 8,803.00"}'), ("schedule_followup", '{"will_run_at_ist": "2026-12-03 09:00"}'))
    note = unanswered_amount(turn(ask, *work), "Reminder set ho gaya - 3 Dec subah 9 baje yaad dila dungi.")
    assert "asked for an amount" in note and "no amount" in note
    assert unanswered_amount(turn(ask, *work), "Dena hai *Rs 8,803*, last date 5 Dec 2026. Reminder 3 Dec subah 9 baje.") == ""
    assert unanswered_amount(turn(ask, *work), "Dena hai ₹12000 tak.") == ""
    assert unanswered_amount(turn(ask, *work), "Last date 5 Dec 2026 hai, reminder 3 Dec ko.") != ""               # a year and dates are not an amount
    assert unanswered_amount(turn(ask, *work), "Kaun sa bill hai, bijli ya paani?") == ""                           # a clarifying question is fine
    assert unanswered_amount(turn("Ye lo bill", *work), "Reminder set ho gaya - 3 Dec subah 9 baje yaad dila dungi.") == ""     # no amount was asked for
    assert unanswered_amount(turn("kitna dena hai?"), "Bill dekhna padega, bhej dijiye.") == ""                       # nothing was looked up this turn: nothing to repeat
