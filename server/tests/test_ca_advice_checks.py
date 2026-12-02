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
