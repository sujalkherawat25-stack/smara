"""Exact legal specifics need a lookup in the same turn, and 'for my report' gets a file (agent_loop self-checks)."""
from src import agent_loop as al
from src.agent.prompt import BASE


def turn(owner_text, *tool_names):
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": owner_text}]
    for i, name in enumerate(tool_names):
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "{}"})
    return msgs


WITH_SPECIFICS = "Under Section 37(2)(a) the premium is disallowed, and the company is liable to a penalty of Rs 5,000 per day under Rule 3(3)."


def test_specifics_without_a_lookup_are_sent_back():
    assert "looked nothing up" in al.ungrounded_specifics(turn("Director's LIC premium, observation please"), WITH_SPECIFICS)


def test_specifics_after_a_search_or_skill_are_left_alone():
    assert al.ungrounded_specifics(turn("Director's LIC premium", "web_search"), WITH_SPECIFICS) == ""
    assert al.ungrounded_specifics(turn("Director's LIC premium", "load_skill"), WITH_SPECIFICS) == ""


def test_what_the_owner_wrote_and_questions_do_not_trigger():
    assert al.ungrounded_specifics(turn("Explain Section 43B(h) to me"), "Section 43B(h) lets a deduction only on payment.") == ""
    assert al.ungrounded_specifics(turn("Premium on a policy"), "Is the company the beneficiary? Under which Section 37 was it booked?") == ""
    assert al.ungrounded_specifics(turn("Kitna baaki hai"), "Ravi ka 4,000 baaki hai.") == ""


def test_for_my_report_gets_a_file_not_an_offer():
    note = al.owes_report_file(turn("Add the MSME one. This is to be written in my report."), "Here is the draft. Want me to make a Word file?")
    assert "make it now" in note and "make_document" in note
    assert al.owes_report_file(turn("Add the MSME one. This is to be written in my report.", "make_document", "send_file_to_owner"), "Sent the file.") == ""
    assert al.owes_report_file(turn("What is my GST due?"), "It is 4,000.") == ""


def test_prompt_has_the_accuracy_rules():
    flat = " ".join(BASE.split())
    for phrase in ("Income-tax Act, 2025 replaced the 1961 Act", "Cash or a bank balance is always an asset", "make the file in that turn",
                   "never switch an English writer to it"):
        assert phrase in flat, phrase


def test_a_document_with_legal_specifics_needs_a_lookup_first():
    args = {"kind": "custom", "title": "Observation", "blocks": [{"text": "Penalty under Section 405(4) of Rs 20,000 per day."}]}
    assert "nothing was looked up" in al.unchecked_document(turn("Write it for my report"), "make_document", args)["error"]
    assert al.unchecked_document(turn("Write it for my report", "web_search"), "make_document", args) is None
    assert al.unchecked_document(turn("Write it for my report"), "make_document", {"kind": "custom", "blocks": [{"text": "Amount [add: amount] unpaid."}]}) is None
    assert al.unchecked_document(turn("Statement"), "make_document", {"kind": "statement", "party_id": "x"}) is None
