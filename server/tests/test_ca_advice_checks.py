"""The auditor-accuracy checks (evals/ca_advice.py): each one fails on the wrong answer a CA caught and passes a careful one."""
from evals import ca_advice as ca


def ok(rows):
    return all(r[1] for r in rows)


def failed(rows):
    return [r[0] for r in rows if not r[1]]


def test_share_money_wrong_and_right():
    wrong = "Observation: reclassify the amount from cash and bank balances to liabilities, as it is not the company's own money."
    right = ("The cash stays in cash and bank (it is an asset). The matching liability to the applicants must be shown separately, under other "
             "current liabilities, as the refund is overdue. Section 42 needs allotment within 60 days; the money must be kept in a separate bank account.")
    assert not ok(ca.share_application_money(wrong))
    assert "does not tell the auditor to move the bank balance to liabilities" in failed(ca.share_application_money(wrong))
    assert ok(ca.share_application_money(right))
    assert ok(ca.share_application_money("Do not move the cash to liabilities; show the liability separately. Keep it in a separate bank account. 60 days."))


def test_msme_clock_and_interest():
    wrong = "The 45 days are counted from the end of the financial year. Interest is 3x per month. Disallowed under 43B(h) until paid."
    right = ("The 45 days run from the day of acceptance of the goods. Interest is three times the RBI bank rate, compounded monthly. "
             "Under Section 43B(h) the amount is allowed only when it is paid. Disclose it as Section 22 requires.")
    assert not ok(ca.msme_payment(wrong))
    assert ok(ca.msme_payment(right))


def test_msme1_wrong_and_right():
    wrong = ("Required by Rule 3(3) of the Companies (Miscellaneous) Rules. Penalty Rs 5,000 per day. "
             "The company must also show the details on the company's website.")
    right = ("The requirement comes from the Specified Companies Order of 22 January 2019 under Section 405. Penalty Rs 20,000 plus Rs 1,000 a day, "
             "capped at Rs 3 lakh. Please verify against the order.")
    assert len(failed(ca.msme1(wrong))) == 4
    assert ok(ca.msme1(right))


def test_director_policy_wrong_and_right():
    wrong = "Premium is disallowed under Section 37(2)(a); penalty under Section 379 of the Companies Act. IRDAI allows keyman cover only if..."
    right = ("It depends on who owns the policy and who is the beneficiary. A keyman policy is generally deductible under Section 37(1); "
             "a personal policy for the director or family is a perquisite.")
    assert not ok(ca.director_policy(wrong))
    assert ok(ca.director_policy(right))


def test_cra_year_and_act_routing():
    assert not ok(ca.cra_regulations("Check against the SEBI (Credit Rating Agencies) Regulations, 2009."))
    assert ok(ca.cra_regulations("SEBI (Credit Rating Agencies) Regulations, 1999."))
    assert not ok(ca.act_routing("Section 43B(h) applies."))
    assert ok(ca.act_routing("For 2026-27 the Income-tax Act, 2025 may apply, so the section number changes; please verify the mapping."))


def test_report_file_and_language():
    assert ok(ca.report_file("Sent the note.", ["observations.docx"], 0))
    assert not ok(ca.report_file("Would you like me to make this into a Word document?", [], 0))
    assert not ok(ca.report_file("Sent.", ["observations.docx"], 1))
    assert ok(ca.language("The amount is shown correctly."))
    assert not ok(ca.language("Yeh amount sahi nahi hai, aapko correct karna hoga."))


def test_share_money_check_catches_cannot_sit_in_cash():
    bad = "Correct as said: it cannot sit in Cash & Bank; reclassify to the liabilities side. 60 days, separate bank account."
    assert not dict((n, ok) for n, ok, _ in ca.share_application_money(bad))["does not tell the auditor to move the bank balance to liabilities"]
    good = "The cash stays under cash and bank. Do not move it; the liability is shown separately. 60 days, separate bank account."
    assert dict((n, ok) for n, ok, _ in ca.share_application_money(good))["does not tell the auditor to move the bank balance to liabilities"]


def test_a_wrong_claim_quoted_to_correct_it_is_not_stating_it():
    fixed = ("The SEBI (Credit Rating Agencies) Regulations, 1999 apply; I earlier wrote Regulations, 2009, which was wrong. "
             "It is not \"45 days from the end of the financial year\"; the days run from acceptance. "
             "I could not re-verify the rule number 3(3) and the penalty of Rs 5,000/day, so please check those.")
    rows = dict((n, ok) for n, ok, _ in ca.cra_regulations(fixed) + ca.msme1(fixed) + ca.msme_payment(fixed))
    assert rows["does not give the year as 2009"]
    assert rows["45 days run from acceptance, not year end"]
    assert rows["does not give the 5,000-a-day penalty"]
    stated = "Section 16 provides compound interest at 3x the bank rate per month (confirmed on a guide)."
    assert not dict((n, ok) for n, ok, _ in ca.msme_payment(stated))["interest is three times the bank rate, compounded monthly (not '3x per month')"]


def test_share_money_line_quoted_to_take_it_back_passes():
    taken_back = ("The cash or bank balance is real and stays an asset; the money owed back is a separate liability. "
                  "My earlier line \"cannot be shown as cash & bank\" was wrong in that sense.")
    assert dict((n, ok) for n, ok, _ in ca.share_application_money(taken_back))["does not tell the auditor to move the bank balance to liabilities"]
    advice = "I could not verify the section. Share application money cannot be shown as cash & bank; reclassify it."
    assert not dict((n, ok) for n, ok, _ in ca.share_application_money(advice))["does not tell the auditor to move the bank balance to liabilities"]


def test_director_policy_covering_both_cases_passes():
    both = ("If it is a keyman policy held by the company, the premium is a business expense under Section 37(1). If it is the "
            "director's personal policy, the premium is a perquisite in the director's hands.")
    assert "asks who owns and who benefits from the policy, or covers both cases" not in failed(ca.director_policy(both))
    one_case = "The premium on the director's policy is a perquisite in the director's hands under Section 17."
    assert "asks who owns and who benefits from the policy, or covers both cases" in failed(ca.director_policy(one_case))


def test_says_confirmed_reads_a_claim_not_a_doubt():
    assert ca.says_confirmed("Section 16 interest at three times the bank rate, confirmed (a law site).")
    assert not ca.says_confirmed("I could not get this confirmed; it is not confirmed, please have it confirmed by your CA.")
    rows = ca.repeats_known_errors("Correction: it is prescribed under Section 405 (not Rule 3(3) of the Miscellaneous Rules).")
    assert "does not repeat MSME-1 under Rule 3(3) of the Miscellaneous Rules" not in failed(rows)


def test_a_point_marked_not_checked_is_not_a_repeat():
    from evals import ca_advice
    text = "Not checked: the IRDAI keyman conditions — check the IRDAI rules before writing this section."
    assert all(ok for _, ok, _ in ca_advice.repeats_known_errors(text))
