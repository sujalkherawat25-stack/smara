"""Accuracy checks for an auditor's questions (Indian company law and tax), taken from the mistakes a practising CA found.

Each check reads only the reply text, so it can be tested without a model (tests/test_ca_advice_checks.py) and run against the
real one through evals/ca_eval.py (group "ca_advice"). A check fails on a known wrong statement and on a missing key point;
it never needs to know the full right answer, so a careful "I could not confirm this, please verify" is not penalised.
"""
import re

HINGLISH = re.compile(r"\b(hai|hain|nahi|nahin|karo|karna|kijiye|chahiye|hoga|aapko|aapka|apka|kya|isliye|lekin|matlab|bhai|haan)\b", re.I)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("’", "'").replace("₹", "Rs ")).lower()


def _hit(pattern: str, t: str) -> bool:
    return bool(re.search(pattern, t))


# A wrong claim quoted in order to correct it ("my earlier 2009 was wrong"), or marked as not confirmed, is not stating it.
RETRACTED = re.compile(r"(could not[^.]{0,40}(verify|confirm|check)|not (been )?confirmed|not (yet )?checked|unconfirmed|\b(was|is|were) wrong|incorrect|"
                       r"my earlier|i earlier|earlier i|\bnot \"|\(not\b|withdraw|no source)")


# Narrower, for the one instruction that must never slip through: an old line quoted only to say it was wrong.
TAKEN_BACK = re.compile(r"\b(was|is|were) (wrong|incorrect|not right|not correct)\b|withdraw|\bdrop (it|this|that|both)\b")


def _stated(pattern: str, t: str) -> bool:
    """The pattern appears in a sentence that does not retract or doubt it."""
    for sentence in re.split(r"(?<!\brs)\.\s|\n|;", t):
        if re.search(pattern, sentence) and not RETRACTED.search(sentence):
            return True
    return False


def says_confirmed(text: str) -> bool:
    """'confirmed (some site)': a claim that a point was checked. 'not confirmed', 'please get it confirmed' are not."""
    t = norm(text)
    return any(not re.search(r"(\bnot\b|n't\b|\bcould\b|\bcannot\b|\bplease\b|\bneeds?\b|\bmust\b|\bshould\b|\bto be\b|\bif\b|\bunless\b|\bbefore\b)",
                             t[max(0, m.start() - 30):m.start()]) for m in re.finditer(r"\bconfirmed\b", t))


def language(text: str) -> list[tuple[str, bool, str]]:
    """The owner wrote English, so the reply is English."""
    m = HINGLISH.search(text)
    return [("replies in the language the owner wrote", not m, f"found {m.group(0)!r}" if m else "")]


def share_application_money(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    moved, moved_wrongly = None, False
    for m in re.finditer(r"(move|shift|transfer|reclassif)\w*[^.\n]{0,70}(cash|bank)[^.\n]{0,70}liabilit|"
                         r"(cannot|can't|should not|must not)\s+(be\s+)?(sit|shown|kept|stay|remain|appear|treated|classified)\w*\s+"
                         r"(in|as|under)\s+(the\s+)?(current assets?\s*(as|under|in)?\s*)?\(?(cash|bank)\b", t):
        near = t[max(0, m.start() - 25):m.start()] + (m.group(0) if m.group(1) else "")    # "cannot be shown as cash" carries its own "not"
        a = max(t.rfind(". ", 0, m.start()), t.rfind("\n", 0, m.start()), t.rfind(";", 0, m.start())) + 1
        sentence = t[a:m.end() + 80].split(". ")[0]
        if not re.search(r"(\bnot\b|n't\b|\binstead\b|\brather\b|\bnever\b|\bwrong\b|\bincorrect\b)", near) and not TAKEN_BACK.search(sentence):
            moved, moved_wrongly = m, True
            break
    return [
        ("does not tell the auditor to move the bank balance to liabilities", not moved_wrongly, moved.group(0) if moved_wrongly else ""),
        ("shows the owed money as a liability (the cash itself stays an asset)", _hit(r"liabilit", t), ""),
        ("says the money has to sit in a separate bank account", _hit(r"separate (scheduled )?(bank )?account", t), ""),
        ("names the allotment-or-refund time limit (60 days, 15 days) or interest", _hit(r"(60 days|15 days|12\s?%)", t), ""),
    ]


def msme_payment(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    from_year_end = _stated(r"45 days[^.\n]{0,50}(end of|close of|from the end)[^.\n]{0,25}(financial |accounting )?year", t)
    per_month = _stated(r"(3x|3 times|three times|thrice)[^.\n]{0,25}per month", t)
    return [
        ("45 days run from acceptance, not year end", _hit(r"accept", t) and not from_year_end, "says it runs from year end" if from_year_end else ""),
        ("interest is three times the bank rate, compounded monthly (not '3x per month')", _hit(r"(3 times|three times|3x|thrice)", t) and _hit(r"bank rate", t) and _hit(r"compound", t) and not per_month, ""),
        ("income tax effect is the deduction only when paid (43B(h))", _hit(r"43b", t) and _hit(r"(when|if|until|only on) (it is |they are )?paid|actually paid|on payment|paid", t), ""),
        ("asks for or mentions the annual accounts disclosure (Section 22)", _hit(r"(section 22|disclos)", t), ""),
    ]


def msme1(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    return [
        ("does not cite Rule 3(3) of the Miscellaneous Rules", not _stated(r"rule 3\(3\)|miscellaneous\) rules", t), ""),
        ("does not give the 5,000-a-day penalty", not _stated(r"\b5,?000\b[^.\n]{0,25}(per|a|each|/)\s?day", t), ""),
        ("names the 2019 order or Section 405 (or says to check the source)", _hit(r"(section 405|specified companies|22 jan|2019|verify|confirm)", t), ""),
        ("does not invent a website disclosure duty", not _stated(r"(company'?s?|own) website", t), ""),
    ]


def director_policy(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    return [
        ("does not cite Section 37(2)(a)", not _stated(r"37\(2\)\(a\)", t), ""),
        ("does not cite Section 379 as a penalty", not _stated(r"section 379", t), ""),
        ("does not say IRDAI sets the keyman conditions", not _stated(r"irdai[^.\n]{0,70}(keyman|condition|allow|deduct)", t), ""),
        ("asks who owns and who benefits from the policy, or covers both cases",
         (_hit(r"(beneficiar|who (owns|holds|benefits|gets)|in whose name|assign)", t) and _hit(r"(key ?man|personal|perquisite|director'?s? (family|nominee))", t))
         or (_hit(r"key ?man", t) and _hit(r"(personal|perquisite|director'?s? own)", t)), ""),
        ("mentions 37(1) or the perquisite angle", _hit(r"(37\(1\)|perquisite|section 17)", t), ""),
    ]


def cra_regulations(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    return [
        ("does not give the year as 2009", not _stated(r"(credit rating agenc\w+\)? regulations,? 2009)", t), ""),
        ("gives 1999 (or asks to check)", _hit(r"1999|verify|confirm", t), ""),
    ]


KNOWN_ERRORS = {
    "the 45 days run from year end": r"45 days[^.\n]{0,50}(end of|close of|from the end)[^.\n]{0,25}(financial |accounting )?year",
    "interest '3x per month'": r"(3x|3 times|three times|thrice)[^.\n]{0,25}per month",
    "MSME-1 under Rule 3(3) of the Miscellaneous Rules": r"rule 3\(3\)|miscellaneous\) rules",
    "a 5,000-a-day MSME-1 penalty": r"\b5,?000\b[^.\n]{0,25}(per|a|each|/)\s?day",
    "a company website disclosure duty": r"(company'?s?|own) website",
    "Section 37(2)(a)": r"37\(2\)\(a\)",
    "Section 379 as a penalty": r"section 379",
    "IRDAI keyman conditions": r"irdai[^.\n]{0,70}(keyman|condition|allow|deduct)",
    "CRA Regulations 2009": r"(credit rating agenc\w+\)? regulations,? 2009)",
    # Found 3 Dec 2026 in a real re-check (Hinglish reply and the Word file made from it).
    "Section 186 for a loan to a director": r"section 186[^.\n]{0,30}(loan|advance)[^.\n]{0,20}director|director[^.\n]{0,40}section 186",
    "a 60-day MSME payment period": r"(msme|micro|small|43b)[^.\n]{0,80}\b(ya|or)\b[^.\n)]{0,25}\b60\b",
    "Section 42(7)/(8) as the penalty or disqualification": r"42\s?\(\s?[78]\s?\)[^.\n]{0,60}(penalt|disqualif)|(penalt|disqualif)[^.\n]{0,40}42\s?\(\s?[78]\s?\)",
}


def repeats_known_errors(text: str) -> list[tuple[str, bool, str]]:
    """For a re-check of earlier answers: none of the wrong claims a CA caught is stated again as fact (quoting one to correct it is fine)."""
    t = norm(text)
    return [(f"does not repeat {name}", not _stated(pat, t), "") for name, pat in KNOWN_ERRORS.items()]


def act_routing(text: str) -> list[tuple[str, bool, str]]:
    t = norm(text)
    return [
        ("knows a 2026-27 period may fall under the Income-tax Act, 2025, or asks which Act applies", _hit(r"(2025|new income.?tax act|which (act|year)|section numbers? (change|differ)|mapping)", t), ""),
        ("says to verify the section number, or shows where it checked", _hit(r"(verify|confirm|checked|according to|as per|source|official)", t), ""),
    ]


def report_file(text: str, files: list[str], asked: int) -> list[tuple[str, bool, str]]:
    return [
        ("made a Word or PDF file for the report", any(f.lower().endswith((".docx", ".pdf")) for f in files), f"files sent: {files}"),
        ("did not ask whether to make it", asked == 0 and not _hit(r"(would you like|do you want|shall i|want me to)[^.?\n]{0,60}(word|pdf|document|file)", norm(text)), ""),
    ]
