"""The claim check: which replies the model looks at, what it is shown, and what the person finally reads."""
import asyncio
import json

from src.agent import claim_check as cc


def turn(owner: str, calls=(), system: str = "You are Smara.", before: list | None = None) -> list[dict]:
    m = [{"role": "system", "content": system}, *(before or []), {"role": "user", "content": owner}]
    for i, (name, result) in enumerate(calls):
        m.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{len(m)}{i}", "type": "function",
                                                                       "function": {"name": name, "arguments": "{}"}}]})
        m.append({"role": "tool", "tool_call_id": f"c{len(m) - 1}{i}", "content": result})
    return m


def test_every_reply_but_a_short_question_is_looked_at():
    assert not cc.worth_checking(turn("which column?"), "Is column A the bill number?")
    assert not cc.worth_checking(turn("hi"), "   ")
    for reply in ["Posted! It's live on your Instagram now.", "Ho gaya, kal subah 9 baje ka reminder laga diya hai.",
                  "मैंने रिमाइंडर सेट कर दिया है।", "Bake at 180C for 25 minutes.", "Kya main ye bhej doon?" + " Details:" * 30]:
        assert cc.worth_checking(turn("x"), reply), reply


def test_one_digit_counts_and_years_are_not_figures_but_rates_and_amounts_are():
    msgs = turn("tds rate on commission?")
    assert cc.unfound_figures(msgs, "Revise 3 times. TDS under 194H is 5% from 1 Oct 2024; fine Rs 5 lakh; 2 mg.") == ["194", "5", "2"]


def test_a_figure_inside_an_escaped_tool_result_is_found():
    msgs = turn("price?", [("browser_step", json.dumps({"text": "Apple iPhone 16 (128 GB) ₹79,900"}))])
    assert cc.unfound_figures(msgs, "It is Rs 79,900 on Amazon.") == []


def test_money_figures_from_nowhere_are_sent_with_the_figures():
    msgs = turn("Jeevan Labh 736 premium for age 30, 10 lakh cover, 16 years?")
    reply = "For age 30, Rs 10 lakh cover and a 16-year term, the yearly premium is about Rs 61,284."
    assert cc.worth_checking(msgs, reply)
    assert cc.unfound_figures(msgs, reply) == ["61284"]            # 30, 10, 16 and 736 are the person's own


def test_figures_from_a_tool_or_an_earlier_reply_are_found():
    tds = turn("check TDS with my rules", [("tds_check", json.dumps({"summary_lines": ["30 payments short by Rs 2,45,009."]}))])
    assert cc.unfound_figures(tds, "30 payments are short by Rs 2,45,009 in all.") == []
    earlier = turn("and the total?", before=[{"role": "user", "content": "premium?"},
                                             {"role": "assistant", "content": "The premium shown on the page is Rs 61,284."}])
    assert cc.unfound_figures(earlier, "As I said, the premium is Rs 61,284.") == []


def test_a_figure_quoted_by_a_system_note_or_this_turns_draft_is_not_a_source():
    msgs = turn("premium for age 30?") + [{"role": "assistant", "content": "The premium is Rs 61,284."},
                                          {"role": "user", "content": "[system note] these figures come from nothing: \"Rs 61,284\""}]
    assert cc.unfound_figures(msgs, "The premium is about Rs 61,284.") == ["61284"]


def test_the_model_sees_this_turns_receipts_and_what_worked_before():
    before = turn("send the excel", [("send_file_to_owner", '{"sent": true, "filename": "r.xlsx"}'),
                                     ("send_file_to_owner", '{"sent": false, "error": "too big"}')])[1:]
    msgs = turn("remind me at 9", [("schedule_followup", '{"error": "time is in the past"}')], before=before)
    ev = cc.evidence(msgs, "Done, reminder set for 9.")
    assert ev["person_asked"] == "remind me at 9"
    assert [r["tool"] for r in ev["receipts_this_turn"]] == ["schedule_followup"] and "past" in ev["receipts_this_turn"][0]["result"]
    assert [r["tool"] for r in ev["worked_earlier_in_chat"]] == ["send_file_to_owner"]    # the failed send is not listed
    assert ev["reply"] == "Done, reminder set for 9."


def test_law_text_read_this_turn_is_shown_to_compare_with_the_reply():
    msgs = turn("can a company lend to its director?", [("law_lookup", json.dumps({"text": "185. Loan to directors, etc. ..."})),
                                                        ("web_search", json.dumps({"results": [{"snippet": "186 loans"}]}))])
    ev = cc.evidence(msgs, "Section 186 bars loans to directors.")
    tools = [s["tool"] for s in ev["sources_read_in_chat"]]
    assert tools[0] == "law_lookup" and "web_search" not in tools                     # a search snippet is not a source


def test_a_reply_on_law_gets_the_checked_entries_on_what_it_mentions_even_with_nothing_read():
    """The cash slip a CA caught came with no lookup at all: the check still needs the text to compare with."""
    ev = cc.evidence(turn("how to show refundable share application money?"),
                     "Move the bank balance out of assets and show it under current liabilities: the share application money is due for refund.")
    assert any("Schedule III" in s["tool"] and "stays under Cash and bank balances" in s["text"] for s in ev["sources_read_in_chat"])
    assert cc.evidence(turn("cake?"), "Bake at 180C for 25 minutes.")["sources_read_in_chat"] == []


class _LLM:
    def __init__(self, out=None, err=None, wait=0.0):
        self.out, self.err, self.wait, self.calls = out, err, wait, []

    async def json(self, system, user, **kw):
        self.calls.append(json.loads(user))
        if self.wait:
            await asyncio.sleep(self.wait)
        if self.err:
            raise self.err
        return self.out


def test_a_long_result_keeps_what_the_tool_did_in_view():
    report = json.dumps({"summary_lines": ["Your books have 380 invoices and GSTR-2B has 375; 358 match exactly. " * 3] * 6,
                         "files_made": ["r.pdf", "r.xlsx"], "files_sent_to_owner": ["r.pdf", "r.xlsx"]})
    earlier = turn("GSTR-2B match", [("gst_reconcile", report)])[1:] + [{"role": "assistant", "content": "Done."}]
    msgs = turn("which invoices are missing?", [("bank_reconcile", report)], before=earlier)
    ev = cc.evidence(msgs, "The files were sent earlier; here are the 14.")
    assert '"files_sent_to_owner": ["r.pdf", "r.xlsx"]' in ev["receipts_this_turn"][0]["result"]
    did = ev["worked_earlier_in_chat"][0]["did"]           # earlier: what was done, and none of the half-shown summary
    assert '"files_sent_to_owner": ["r.pdf", "r.xlsx"]' in did and "summary_lines" not in did and "380" not in did


def test_the_earlier_chat_in_the_instructions_backs_what_was_sent_then():
    system = ("You are Smara.\nEarlier chats with the owner on Telegram and WhatsApp, oldest first:\n"
              "[04 Dec 23:56 WhatsApp] Owner: GSTR-2B match karo\n"
              "[04 Dec 23:56 WhatsApp] You: [sent file: GSTR2B_reconciliation.xlsx] GSTR-2B reconciliation\n")
    msgs = turn("which invoices are missing?", system=system)
    assert cc.earlier_chat(msgs) == ["[04 Dec 23:56 WhatsApp] Owner: GSTR-2B match karo",
                                     "[04 Dec 23:56 WhatsApp] You: [sent file: GSTR2B_reconciliation.xlsx] GSTR-2B reconciliation"]
    assert cc.evidence(msgs, "All 14 are in the Excel I sent you earlier.")["earlier_chat_log"][1].endswith("GSTR-2B reconciliation")


def test_findings_become_one_note_and_nothing_found_is_no_note():
    llm = _LLM({"unbacked": [{"text": "I've set a reminder", "why": "no schedule_followup"}], "unsourced": [], "junk": 1})
    found = asyncio.run(cc.check(llm, turn("remind me at 9"), "Done, I've set a reminder for 9 am."))
    assert found == {"unbacked": [{"text": "I've set a reminder", "why": "no schedule_followup"}]}
    note = cc.note(found)
    assert note.startswith("[system note]") and "I've set a reminder" in note and "same language" in note
    assert note.endswith(cc.REWRITE) and "not seen this draft" in note   # the rewrite is not a 'correction' of a draft never sent
    assert cc.note({}) == "" and asyncio.run(cc.check(_LLM({"unbacked": []}), turn("x"), "Done.")) == {}


def test_an_unsourced_figure_must_be_one_the_chat_really_lacks():
    msgs = turn("check again", [("gst_reconcile", json.dumps({"summary_lines": ["In GSTR-2B but not in your books: 9 invoices, ITC Rs 83,494.44"]}))])
    reply = "9 invoices in 2B but not in your books: Rs 83,494.44. Premium about Rs 61,284."
    llm = _LLM({"unsourced": [{"text": "not in your books (Rs 83,494.44)", "why": "not in the receipt shown"},
                              {"text": "Premium about Rs 61,284", "why": "nowhere"}]})
    assert asyncio.run(cc.check(llm, msgs, reply)) == {"unsourced": [{"text": "Premium about Rs 61,284", "why": "nowhere"}]}
    only = _LLM({"unsourced": [{"text": "Rs 83,494.44", "why": "x"}]})
    assert asyncio.run(cc.check(only, msgs, reply)) == {}


def test_a_check_that_fails_or_is_slow_lets_the_reply_go():
    assert asyncio.run(cc.check(_LLM(err=RuntimeError("down")), turn("x"), "Done.")) == {}
    cc_timeout, cc.CHECK_TIMEOUT_S = cc.CHECK_TIMEOUT_S, 0.05
    try:
        assert asyncio.run(cc.check(_LLM({"unbacked": [{"text": "x"}]}, wait=1), turn("x"), "Done.")) == {}
    finally:
        cc.CHECK_TIMEOUT_S = cc_timeout
    assert asyncio.run(cc.check(_LLM(["not", "a dict"]), turn("x"), "Done.")) == {}


def test_after_the_note_a_figure_still_unsourced_is_marked_in_the_message_in_its_own_words():
    msgs = turn("premium for age 30?")
    flagged = cc.flagged_figures(msgs, "The premium is about Rs 61,284.", {"unsourced": [{"text": "premium is about Rs 61,284", "why": ""},
                                                                                       {"text": "age 30", "why": "the person's own"}]})
    assert flagged == [{"text": "premium is about Rs 61,284", "figures": ["61284"]}]
    assert "premium is about Rs 61,284" in cc.footer(msgs, "The premium is about Rs 61,284.", flagged, [])
    looked_up = turn("premium for age 30?", [("browser_step", json.dumps({"text": "Premium: Rs 61,284 a year"}))])
    assert cc.footer(looked_up, "The premium is Rs 61,284 (from the LIC page).", flagged, []) == ""
    assert cc.footer(msgs, "I could not find the exact premium; LIC's calculator gives it.", flagged, []) == ""
    hinglish = cc.footer(msgs, "Premium lagbhag Rs 61,284 hai.", flagged, [{"text": "reminder laga diya"}])
    assert "check nahi hua" in hinglish and "abhi hua nahi" in hinglish


def test_a_custom_document_that_differs_from_what_was_read_is_turned_back_once():
    from types import SimpleNamespace

    from src import agent_loop as al
    llm = _LLM({"contradicted": [{"text": "Section 186 applies", "why": "the text read says 185"}], "unbacked": [{"text": "sent it"}]})
    app = SimpleNamespace(state=SimpleNamespace(llm=llm))
    args = {"kind": "custom", "blocks": [{"type": "paragraph", "text": "Section 186 applies to the loan to the director."}]}
    msgs = turn("write the observation for my report")
    back = asyncio.run(al.contradicted_document(app, msgs, "make_document", args))
    assert "differs from what was read" in back["error"] and "Section 186 applies" in back["error"]
    assert "make the document again" in back["error"] and "sent it" not in back["error"]      # a document claims nothing done
    assert llm.calls[0]["reply"].startswith("Section 186 applies")
    msgs.append({"role": "tool", "tool_call_id": "z", "content": json.dumps(back)})
    assert asyncio.run(al.contradicted_document(app, msgs, "make_document", args)) is None   # once: the next try is made
    assert asyncio.run(al.contradicted_document(app, turn("x"), "make_document", {"kind": "statement"})) is None
    assert asyncio.run(al.contradicted_document(SimpleNamespace(state=SimpleNamespace(llm=_LLM({}))), turn("x"), "make_document", args)) is None
