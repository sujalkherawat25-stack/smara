"""Citations must come from something read, known swaps are caught, and the bank balance is never called the liability: in English
and in Hinglish. The texts below are the reply and the Word file Smara sent an auditor after he said "yes" to corrections (names and
amounts were never in them; the shape and wording are kept)."""
import asyncio
import json

from src import agent_loop as al
from src.agent import law_checks as lc, statutes
from src.agent.policy import tier_of
from src.agent.tools import TOOL_NAMES, TOOLS

HINGLISH_REPLY = (
    "Haan — maine dobara check kar liya. Ye rahi corrected picture, sources ke saath:\n\n"
    "*1. Share application money (2017 se pending)*\n"
    "• Section 42(6) Companies Act, 2013: allotment 60 din ke andar, warna refund next 15 din mein with 12% p.a. interest (Rule 14, "
    "Companies (Prospectus and Allotment of Securities) Rules, 2014). Ye Indian Kanoon aur IncorpX dono par confirm hua.\n"
    "• Balance sheet mein cash & bank ke under current asset dikhana galat hai — ye liability hai (applicants ko wapas dena hai). "
    "Ye point pehle se sahi tha, waisa hi rakhna.\n\n"
    "*2. MSME payment default + Form MSME-1*\n"
    "• Non-filing par Section 405(4) penalty — company par up to Rs 3 lakh.\n"
    "• Income-tax side: Section 43B(h) — micro/small supplier ko 45 din (ya agreement se 60) mein pay na karne par deduction us saal nahi milti.\n\n"
    "*3. Director ka LIC policy*\n"
    "• Companies Act side: agar policy ko loan/advance ki tarah treat kiya jaye to Section 186 (loan to director) ki compliance check karni chahiye.\n")

WORD_BLOCKS = [
    {"type": "paragraph", "text": "Implications: (a) The amount, not being refunded within the prescribed time, assumes the character of a "
     "deposit; (b) non-compliance attracts penalty under Section 42(7) and disqualification of the directors under Section 42(8); "
     "(c) the amount is wrongly presented under Current Assets as Cash & Bank — it is a liability owed to the applicants and "
     "requires reclassification in the financial statements."},
    {"type": "paragraph", "text": "Criteria: (a) Section 15 of the MSMED Act, 2006 read with the 45-day payment rule requires payment to "
     "micro/small suppliers within 45 days of acceptance of goods/services (or the agreed period, not exceeding 45 days); (b) Section "
     "405 of the Companies Act, 2013 requires a half-yearly return in Form MSME-1."},
    {"type": "paragraph", "text": "(b) if the amount is regarded as a loan or advance to the director, Section 186 of the Companies Act, 2013 applies."},
    {"type": "note", "text": "Note: The sections cited above are as verified from public sources on 03 December 2026."},
]


def turn(owner_text, *calls):
    """calls: tool names, or (name, result dict) pairs."""
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": owner_text}]
    for i, call in enumerate(calls):
        name, result = call if isinstance(call, tuple) else (call, {})
        msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": name, "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": json.dumps(result, ensure_ascii=False)})
    return msgs


def lookup(query):
    return ("law_lookup", asyncio.run(statutes.law_lookup(None, None, {"query": query})))


SNIPPETS = ("web_search", {"results": [{"title": "Section 42 Companies Act", "snippet": "Section 42(7) ... Section 42(8) ... penalty ... "
                                        "Section 186 loan to director ... 405(4) Rs 3 lakh"}]})


def test_citations_are_read_in_every_shape():
    shown = [c["shown"] for c in lc.citations("Sections 42(7)/(8) apply; u/s 43B(h); 185(4) aur 186; Rule 14(6); Regulations, 1999; "
                                              "penalty Rs 3 lakh")]
    assert {"Section 42(7)", "Section 42(8)", "Rs 300,000", "Regulations, 1999"} <= set(shown)
    assert any("43B(h)" in s for s in shown) and any("185(4)" in s for s in shown) and any("Rule 14(6)" in s for s in shown)


def test_search_snippets_never_back_a_citation():
    missing = [c["shown"] for c in lc.ungrounded(turn("Yess", SNIPPETS, SNIPPETS), HINGLISH_REPLY)]
    assert "Section 186" in missing and "Section 42(6)" in missing and "Section 405(4)" in missing


def test_the_real_hinglish_reply_is_sent_back_with_every_problem():
    note = al.citation_check(turn("Yess", SNIPPETS, SNIPPETS, SNIPPETS, SNIPPETS), HINGLISH_REPLY)
    assert "law_lookup" in note and "Section 186" in note
    assert "verified or confirmed" in note                   # "confirm hua" after snippets only
    assert "Section 185" in note                              # 186 cited for a loan to a director
    assert "no 60-day period" in note                         # "45 din (ya agreement se 60)"
    assert "stays an asset" in note                           # "cash & bank ... galat hai — ye liability hai"


def test_after_law_lookup_only_the_known_errors_remain():
    msgs = turn("Yess", lookup("section 42 share application allotment rule 14"), lookup("loan to director 185 186"),
                lookup("MSME 43B(h) section 15 405 MSME-1"))
    assert lc.ungrounded(msgs, HINGLISH_REPLY) == []
    note = al.citation_check(msgs, HINGLISH_REPLY)
    assert "not stated" not in note and "Section 185" in note and "stays an asset" in note


def test_a_correct_hinglish_answer_after_lookups_passes():
    right = ("Share application money bank mein hai, isliye cash & bank asset hi rahega; refund due hai to applicants ko wapas dena hai, "
             "wo alag se current liability hai (Schedule III). Section 42(6): 60 din mein allotment, warna 15 din mein refund, phir 12% "
             "interest. Director ko loan Section 185 mein aata hai. MSMED Section 15: agreement na ho to 15 din, agreement ho to bhi "
             "max 45 din; Section 43B(h) yahi limit leta hai.")
    msgs = turn("Yess", lookup("share application money schedule iii section 42"), lookup("loan to director"), lookup("MSME 43B(h)"))
    assert al.citation_check(msgs, right) == ""
    assert al.unchecked_footer(msgs, right) == ""


def test_the_real_word_file_is_turned_back_with_each_error():
    args = {"kind": "custom", "format": "docx", "title": "Observations", "blocks": [dict(b) for b in WORD_BLOCKS]}
    err = al.unchecked_document(turn("Combining all the observations in english", SNIPPETS), "make_document", args)["error"]
    for expected in ("42(10) the penalty", "no disqualification", "Section 185", "15 days from acceptance", "stays an asset",
                     "verified or confirmed"):
        assert expected in err, expected


def test_a_third_try_goes_out_with_the_problems_written_in_and_no_false_verified():
    args = {"kind": "custom", "blocks": [dict(b) for b in WORD_BLOCKS]}
    msgs = turn("Combining all the observations in english", SNIPPETS)
    for _ in range(2):
        msgs.append({"role": "tool", "tool_call_id": "z", "content": json.dumps(al.unchecked_document(msgs, "make_document", args))})
    assert al.unchecked_document(msgs, "make_document", args) is None
    text = " ".join(b["text"] for b in args["blocks"])
    assert "verified from public sources" not in text and "(not verified)" in text
    assert args["blocks"][-1]["text"].startswith("Check before use.") and "Section 42(8)" in args["blocks"][-1]["text"]


def test_footer_names_what_is_still_unchecked_in_the_readers_language():
    footer = al.unchecked_footer(turn("Yess", SNIPPETS), HINGLISH_REPLY)
    assert "check nahi hue" in footer and "Section 186" in footer and "laagu nahi" in footer
    english = al.unchecked_footer(turn("Yes", SNIPPETS), "Under Section 18 of the MSMED Act the supplier can go to the Council.")
    assert "Not checked against the Act text" in english and "Section 18" in english


def test_cash_check_in_english_and_hinglish_and_what_it_leaves_alone():
    assert lc.cash_taken_out("Balance sheet mein cash & bank ke under dikhana galat hai — ye liability hai.")
    assert lc.cash_taken_out("The amount is wrongly presented under Current Assets as Cash & Bank — it is a liability owed to the applicants.")
    assert lc.cash_taken_out("Reclassify the amount from cash and bank to liabilities.")
    assert not lc.cash_taken_out("The bank balance stays an asset; the refundable money is a separate current liability.")
    assert not lc.cash_taken_out("Cash ko liabilities mein shift nahi karna; cash asset hi rahega, alag se liability dikhani hai.")
    assert not lc.cash_taken_out("The cash should not be moved to liabilities.")


def test_swaps_are_caught_and_right_statements_left_alone():
    assert lc.confusions("Section 186 (loan to director) applies.")
    assert not lc.confusions("Loans to a director fall under Section 185; Section 186 covers loans to other companies.")
    assert lc.confusions("Penalty under Section 42(8).") and lc.confusions("Section 42(10): whichever is higher.")
    assert lc.confusions("MSME supplier ko 60 din mein pay karna hai.")
    assert not lc.confusions("Form MSME-1 covers dues pending more than 45 days.")
    assert lc.confusions("SEBI (Credit Rating Agencies) Regulations, 2009 apply.")
    assert not lc.confusions("My earlier Section 186 for the director loan was wrong.")


def test_verified_claims_in_both_languages():
    assert lc.claims_verified("Ye Indian Kanoon par confirm hua.") and lc.claims_verified("as verified from public sources")
    assert lc.claims_verified("Ye point pehle se sahi tha.")
    assert not lc.claims_verified("CA se confirm kar lena.") and not lc.claims_verified("This is not confirmed yet.")
    assert not lc.claims_verified("should be re-verified against the Act")


def test_law_lookup_finds_the_right_section_and_says_when_it_has_nothing():
    first = lambda q: asyncio.run(statutes.law_lookup(None, None, {"query": q}))["found"][0]["title"]
    assert first("loan to director") .startswith("Section 185")
    assert first("Section 42 share application money refund") .startswith("Section 42")
    assert "MSMED" in first("MSME supplier payment 45 days")
    none = asyncio.run(statutes.law_lookup(None, None, {"query": "keyman insurance 10(10D)"}))
    assert none["found"] == [] and "OPEN the official page" in none["next"]


def test_every_checked_line_backs_its_own_citations():
    for entry in statutes.STATUTES:
        lines = "\n".join(entry["lines"])
        assert lc.ungrounded(turn("x", ("law_lookup", {"found": [{"text": entry["lines"]}]})), lines) == [], entry["id"]


def test_law_lookup_is_a_read_tool_and_search_no_longer_says_answer_from_snippets():
    assert "law_lookup" in TOOL_NAMES and tier_of("law_lookup", {}) == "T0"
    search = next(t for t in TOOLS if t["function"]["name"] == "web_search")["function"]["description"]
    assert "Answer from the snippets" not in search and "open the best results" in search


def test_legal_turns_think_at_max_and_ordinary_chat_does_not():
    legal = turn("Section 42 share application money pending since 2017, observation please")
    assert al.careful(legal) and al.heavy(legal)
    follow = [*legal, {"role": "assistant", "content": "Under Section 42(6) ..."}, {"role": "user", "content": "Combining all in english"}]
    assert al.careful(follow)
    assert not al.careful(turn("hi")) and not al.careful(turn("Ravi ka kitna baaki hai?"))


def test_many_searches_on_a_legal_question_say_open_the_page_not_answer_now():
    msgs = turn("Section 42 and MSME-1 re-check please", *["web_search"] * 4)
    advice = al.search_advice(msgs)
    assert "no page opened" in advice and "law_lookup" in advice and "answer now" not in advice
    assert "answer now" in al.search_advice(turn("best biryani in Kota", *["web_search"] * 4))


def test_false_alarms_seen_on_the_real_model_stay_quiet():
    """Shapes from the branch's real-model run: each was flagged though nothing was wrong."""
    msgs = turn("x", lookup("deposit rules 2(1)(c)(vii) DPT-3"), lookup("MSME 43B(h) section 15"))
    assert not [c for c in lc.citations("Rule 2(1)(c)(vii), Deposits Rules 2014 covers it.") if c["num"] == "201"]
    assert lc.citations("the Order, 2019 (S.O. 368(E), 22 Jan 2019)") == []
    assert lc.ungrounded(msgs, "Two points were not read in any source — the 2025 clause and section 37(3) — so they are removed; "
                               "I have not checked them.") == []
    both = ("With no written agreement the limit is 15 days from acceptance. With one, payment is due by the agreed date, which can "
            "never exceed 45 days from acceptance (MSMED Act sections 15 and 2(b)).")
    assert lc.confusions(both) == []
    assert lc.confusions("MSMED Act section 15 requires payment within 45 days of acceptance.")      # still caught alone
    assert [c["shown"] for c in lc.ungrounded(msgs, "Section 37(3) also applies.")] == ["Section 37(3)"]


def test_a_list_label_on_the_next_line_is_not_a_sub_section():
    text = lc.document_text([{"type": "paragraph", "text": "subject to the exceptions in Section 185(3). (b) The tax treatment depends on the owner."}])
    assert [c["shown"] for c in lc.citations(text)] == ["Section 185(3)"]


def test_the_right_section_42_wording_is_not_flagged():
    assert lc.confusions("2. Section 42: the penalty is under 42(10). 42(8) is the return of allotment, and Section 42 has no "
                         "director disqualification.") == []
    assert lc.confusions("The penalty is 42(10), not 42(8), which is the return of allotment.") == []
    assert len(lc.confusions("Non-compliance attracts penalty under Section 42(7) and disqualification of the directors under "
                             "Section 42(8).")) == 2


def test_a_point_the_reply_takes_back_is_not_listed_again_in_the_footer():
    text = ("Form MSME-1 is filed under the Order, 2019. My earlier 'Rule 3(3), Companies (Miscellaneous) Rules 2014' was wrong. "
            "Section 379 is about foreign companies, so that point is withdrawn.")
    footer = al.unchecked_footer(turn("Yess", lookup("MSME-1 405")), text)
    assert "3(3)" not in footer and "379" not in footer


# What a reply says ABOUT a section is checked on its own. Seen live: a TDS sheet arrived alone and Smara asked for rates, offering
# "194H: 2%? (it went up to 5% from 1 Oct 2024)" and "194I: 2%? (10% for plant & machinery?)", both wrong and from memory. The
# section numbers were in the owner's file, so nothing caught it.
TDS_SHEET = ("open_spreadsheet", {"file": "payments.xlsx", "sheets": [{"sheet": "TDS working", "columns": [
    {"col": "F", "header": "TDS Sec", "text_examples": ["194C", "194H", "194I", "194J"]},
    {"col": "G", "header": "Gross Amt (Rs)"}, {"col": "H", "header": "TDS Deducted (Rs)"}]}]})
RATES_QUESTION = ("Got your TDS file: 320 payments. Sections used: 194C, 194H, 194I, 194J.\n\n"
                  "Before I check it, tell me the rates to apply:\n"
                  "• 194C: Individual/HUF 1%, Company 2%?\n"
                  "• 194H: 2%? (it went up to 5% from 1 Oct 2024; which one do you use?)\n"
                  "• 194I: 2%? (10% for plant & machinery?)\n"
                  "• Any threshold, e.g. nothing on payments up to Rs 30,000 (194C)?\n"
                  "Reply with your rates and I'll run the check.")


def test_rates_offered_in_a_question_are_facts_that_need_a_source():
    unread = {c["shown"].split(":")[0]: c for c in lc.ungrounded(turn("[The owner attached a file]", TDS_SHEET), RATES_QUESTION)}
    assert set(unread) == {"194C", "194H", "194I"}          # the sections themselves are in the file; their figures are not
    assert all(c["kind"] == "fact" for c in unread.values())
    assert "5%" in unread["194H"]["shown"] and "1 Oct 2024" in unread["194H"]["shown"] and "Rs 30,000" in unread["194C"]["shown"]
    note = al.citation_check(turn("[The owner attached a file]", TDS_SHEET), RATES_QUESTION)
    assert "194H: " in note and "counts on its own" in note and "Which rate do you use" in note


def test_the_same_question_without_figures_passes():
    ask = "Got your TDS file. Sections used: 194C, 194H, 194I, 194J. Which rate do you use for each, and is there a threshold?"
    assert lc.ungrounded(turn("[The owner attached a file]", TDS_SHEET), ask) == []
    assert al.citation_check(turn("[The owner attached a file]", TDS_SHEET), ask) == ""


def test_a_page_that_states_the_rate_and_date_backs_them_and_only_them():
    page = ("browser_step", {"text": "Section 194H: Commission or brokerage. Rate: 2 per cent with effect from the 1st day of October, "
                                     "2024 (earlier five per cent). Section 194I(a) plant and machinery: two per cent."})
    ok = "194H is 2% from 1 Oct 2024 (it was 5% before). For plant and machinery 194I(a) is 2%."
    assert lc.ungrounded(turn("194H rate?", page), ok) == []
    wrong = "194H is 2% from 1 Apr 2025, and 194I(a) for plant and machinery is 10%."
    shown = {c["shown"] for c in lc.ungrounded(turn("194H rate?", page), wrong)}
    assert shown == {"194H: 1 Apr 2025", "194I(a): 10%"}


def test_the_owners_own_rules_back_a_reply_that_repeats_them():
    owner = ("Check TDS: 194C individual 1%, company 2%, no TDS on a single payment of rupees 30,000 or less; 194J 10%, 194I 10%, "
             "194H 2%; no PAN 20%.")
    reply = ("Rules I applied, as you gave them: 194C Individual 1% / Company 2%, nothing on a single payment of Rs 30,000 or less; "
             "194H 2%; 194I 10%; 194J 10%.")
    assert lc.ungrounded(turn(owner, TDS_SHEET), reply) == []


def test_report_figures_beside_a_section_are_arithmetic_not_law():
    result = ("tds_check", {"summary_lines": ["Short deducted: 30 payments. Examples: PV/0118 194C short Rs 57,437.00 (20% (no PAN))."]})
    reply = "30 payments are short. The biggest: PV/0118 under 194C, short Rs 57,437 (20%, no PAN). In all 194C is short Rs 1,23,456."
    assert lc.ungrounded(turn("check tds", TDS_SHEET, result), reply) == []


def test_a_figure_marked_unchecked_is_not_sent_back():
    reply = "194H: 2% (not checked; please confirm with your CA). Which rate do you use?"
    assert lc.ungrounded(turn("[The owner attached a file]", TDS_SHEET), reply) == []


def test_lettered_sections_are_read_bare_but_units_times_and_forms_are_not():
    shown = {c["shown"] for c in lc.citations("Sections used: 194C, 194H; 80C limit; 206AA; call at 10AM; a 220V pump; 64GB; "
                                              "Form 26AS; GSTR-3B; B2B; bill no 12AB")}
    assert {"194C", "194H", "80C", "206AA"} <= shown
    assert not shown & {"10AM", "220V", "64GB", "26AS", "3B", "2B", "12AB"}


def test_a_section_not_read_at_all_is_named_as_before():
    unread = [c["shown"] for c in lc.ungrounded(turn("rate?"), "Under Section 194Q the rate is 0.1% above Rs 50 lakh.")]
    assert unread == ["Section 194Q"]


def test_a_file_total_beside_a_section_is_not_a_limit():
    """Seen on a real reply: 'across' read as 'cross' turned the file's own total into an unchecked TDS limit, shown with a stray comma."""
    reply = ("I can see your file: 320 payment vouchers, gross total Rs 6,08,94,500 and TDS deducted Rs 42,59,794, across sections "
             "194C, 194H, 194I and 194J. Paid Rs 5,00,000 to Sharma Traders Private Limited under 194C.")
    assert [f for f in lc.facts(reply) if f["value"][0] == "Rs"] == []
    limit = lc.facts("Under 194C no TDS if a payment crosses Rs 30,000, or Rs 1,00,000 in a year.")
    assert {f["shown"] for f in limit} >= {"Rs 30,000", "Rs 1,00,000"}


def test_the_period_of_the_owners_own_data_is_not_a_date_the_law_sets():
    """Seen on a real reply: the sheet's own 'Apr-Oct 2026' beside 194C was flagged as an unchecked fact."""
    sheet = ("open_spreadsheet", {"sheets": [{"columns": [{"header": "Pymt Date", "text_examples": ["01.04.2026"]}, {"header": "Section", "text_examples": ["194C", "194H", "194I", "194J"]}],
                                             "first_rows": [{"B Pymt Date": "2026-10-02 00:00:00", "F Section": "194C"}]}]})
    reply = "320 vendor payments (Apr-Oct 2026), TDS deducted Rs 42,59,794, across sections 194C, 194H, 194I and 194J."
    assert lc.ungrounded(turn("[The owner attached a file]", sheet), reply) == []
    # a date the law sets is still caught, even with a sheet of 2026 payments open
    memory = "Under 194H the rate went down to 2% from 1 Oct 2024."
    caught = lc.ungrounded(turn("rate?", sheet), memory)
    assert len(caught) == 1 and "1 Oct 2024" in caught[0]["shown"] and "2%" in caught[0]["shown"]
