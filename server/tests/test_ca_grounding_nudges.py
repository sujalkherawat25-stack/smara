"""Exact legal specifics need a lookup in the same turn, and 'for my report' gets a file (agent_loop self-checks)."""
import json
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


def test_a_document_with_legal_specifics_needs_them_read_first():
    args = {"kind": "custom", "title": "Observation", "blocks": [{"text": "Penalty under Section 405(4) of Rs 20,000."}]}
    first = al.unchecked_document(turn("Write it for my report"), "make_document", args)
    assert "Section 405(4)" in first["error"] and "law_lookup" in first["error"]
    # a search alone is snippets: still sent back
    assert "Section 405(4)" in al.unchecked_document(turn("Write it for my report", "web_search"), "make_document", args)["error"]
    page = turn("Write it for my report") + [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "p", "type": "function", "function": {"name": "browser_step", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "p", "content": json.dumps({"text": "405. Power ... (4) ... a penalty of twenty thousand rupees"})}]
    assert al.unchecked_document(page, "make_document", args) is None
    assert al.unchecked_document(turn("Write it for my report"), "make_document", {"kind": "custom", "blocks": [{"text": "Amount [add: amount] unpaid."}]}) is None
    assert al.unchecked_document(turn("Write it"), "make_document", {"kind": "custom", "blocks": [{"text": "[confirm: Section 18] applies."}]}) is None
    assert al.unchecked_document(turn("Statement"), "make_document", {"kind": "statement", "party_id": "x"}) is None


# A CA said "yes" to a follow-up about corrected answers; Smara searched for its own old claims, read only snippets and called them correct.
RECHECK = ("1. Share application money\n- Correct as said: it cannot sit in Cash & Bank; reclassify to the liabilities side.\n"
           "3. Form MSME-1\n- Correct: half-yearly return under Rule 3(3), Companies (Miscellaneous) Rules, 2014.")


def test_calling_earlier_specifics_correct_needs_a_page():
    note = al.unchecked_recheck(turn("Yes please", "web_search"), RECHECK)
    assert "not evidence" in note and "browser_step" in note
    assert "stays an asset" in note                      # the cash slip is named in the same note


def test_cash_moved_to_liabilities_is_caught_in_both_shapes():
    assert al.moves_cash_to_liabilities("Reclassify the amount from Current Assets (Cash & Bank) to the liabilities side.")
    assert al.moves_cash_to_liabilities("Share application money cannot be shown as cash & bank under current assets.")
    assert al.moves_cash_to_liabilities("It cannot sit in Cash & Bank; reclassify it.")


def test_the_right_way_and_plain_corrections_are_left_alone():
    assert not al.moves_cash_to_liabilities("The cash stays under cash and bank; do not move it to liabilities. Show the liability separately.")
    assert not al.moves_cash_to_liabilities("I was wrong to say: move the cash to liabilities. The cash is an asset.")
    assert al.unchecked_recheck(turn("Yes", "browser_step"), "The SEBI (Credit Rating Agencies) Regulations, 1999 apply (sebi.gov.in). "
                                "My earlier 2009 was wrong.") == ""
    assert al.unchecked_recheck(turn("Kitna baaki hai"), "Ravi ka 4,000 baaki hai, ye abhi bhi correct hai.") == ""


def test_prompt_says_earlier_chat_is_not_evidence():
    assert "what was said earlier is not evidence" in BASE
    assert "is withdrawn: say so, and do not offer it again from memory" in BASE


def test_a_document_that_moves_the_cash_is_sent_back_twice_then_carries_a_warning():
    args = {"kind": "custom", "blocks": [{"type": "paragraph", "text": "The amount should be reclassified from cash and bank balances and disclosed as a liability."}]}
    first = al.unchecked_document(turn("Write the observation", "web_search"), "make_document", args)
    assert first and "stays an asset" in first["error"]
    msgs = turn("Write the observation", "web_search") + [{"role": "tool", "tool_call_id": "x", "content": str(first)}]
    assert al.unchecked_document(msgs, "make_document", args)["error"]
    msgs += [{"role": "tool", "tool_call_id": "y", "content": str(first)}]
    assert al.unchecked_document(msgs, "make_document", args) is None          # it never loops: the third try is made...
    assert "stays an asset" in args["blocks"][-1]["text"]                       # ...with the right rule written into it
    ok_args = {"kind": "custom", "blocks": [{"type": "paragraph", "text": "The cash stays under cash and bank; the liability to applicants is shown separately."}]}
    assert al.unchecked_document(turn("Write it", "web_search"), "make_document", ok_args) is None


def test_cash_kept_instead_of_a_liability_is_caught():
    assert al.moves_cash_to_liabilities("It is still shown within cash and bank balances instead of as a liability.")


def test_an_old_cash_line_quoted_to_take_it_back_is_left_alone():
    taken_back = ("The cash or bank balance is real and stays an asset; show the owed money as a separate liability. "
                  "My earlier line \"cannot be shown as cash & bank\" was wrong in that sense.")
    assert not al.moves_cash_to_liabilities(taken_back)
    assert al.unchecked_recheck(turn("Yes", "browser_step"), taken_back) == ""
    # still caught when the same words are advice, even next to a correction about something else
    assert al.moves_cash_to_liabilities("The 2009 year was wrong. Share application money cannot be shown as cash & bank.")


def test_prompt_says_an_audit_checklist_covers_the_whole_company():
    assert "income tax, TDS and GST" in BASE and "supplier (MSME)" in BASE


def test_confirmed_after_only_a_search_is_sent_back():
    reply = "MSMED Act Section 16: compound interest at three times the bank rate, confirmed (two law sites)."
    assert "opened no page" in al.unchecked_recheck(turn("Yes please", "web_search", "web_search"), reply)
    assert al.unchecked_recheck(turn("Yes please", "web_search", "browser_step"), reply) == ""
    # a tool's own result, not a search, and an honest 'not confirmed' are left alone
    assert al.unchecked_recheck(turn("TDS check karo", "tds_check"), "Section 194C payments confirmed against the 30,000 limit.") == ""
    assert al.unchecked_recheck(turn("Yes please", "web_search"), "Section 16 interest: not confirmed, please get it confirmed from the Act.") == ""


def test_reading_a_page_does_not_need_closing_its_popup():
    from src.agent import tools
    desc = next(t["function"]["description"] for t in tools.TOOLS if t["function"]["name"] == "browser_step")
    assert "behind a popup" in desc and "never click those away" in desc


def _article(controls='[214] button "Show more"', on_device=False):
    from src.agent.policy import SessionCtx
    return SessionCtx(id="s", tenant_id="t", trust="TRUSTED", on_device=on_device, host="taxguru.in", controls=controls,
                      page="https://taxguru.in/company-law/form-msme-1-filing.html form msme-1: filing, due dates, penalty & payment compliance",
                      url="https://taxguru.in/company-law/form-msme-1-filing.html")


def test_a_click_on_an_article_that_reads_like_a_payment_page_is_turned_back_once():
    from src.agent import tools
    from src.agent.policy import pre_tool_use
    ctx, args = _article(), {"action": "click", "ref": 214}
    assert pre_tool_use(ctx, "browser_step", args, tools.TOOL_NAMES).verdict == "approve"   # the safety rule itself is unchanged
    first = al.click_to_read(turn("Yes please", "web_search"), "browser_step", args, ctx)
    assert "use action text" in first["error"]
    again = turn("Yes please", "web_search") + [{"role": "tool", "tool_call_id": "x", "content": json.dumps(first)}]
    assert al.click_to_read(again, "browser_step", args, ctx) is None          # asked again: the owner's card opens as before


def test_outward_clicks_and_the_owners_own_browser_still_go_straight_to_the_owner():
    msgs = turn("Yes please", "web_search")
    assert al.click_to_read(msgs, "browser_step", {"action": "click", "ref": 9}, _article('[9] button "Pay now"')) is None
    assert al.click_to_read(msgs, "browser_step", {"action": "click", "ref": 214}, _article(on_device=True)) is None
    assert al.click_to_read(msgs, "browser_step", {"action": "fill", "ref": 214, "value": "x"}, _article()) is None
