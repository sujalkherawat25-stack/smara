"""A small, checked set of the Indian law an auditor asks about most, for law_lookup.

Each entry was read from the Act text (or a site reproducing it) on the date given, not written from memory. A CA caught Smara
mixing up neighbouring sections (185 and 186, the sub-sections of 42) and periods (MSMED 15 and 45 days) when it worked from
search snippets; these entries are what it quotes instead. Every line names its section in full ("Section 42(8)") so that a
citation in a reply can be matched against what was read (law_checks.py).

Not covered here (look it up and open the page): the Income-tax Act, 2025 and its section numbers, Section 17(2)/10(10D)
(perquisites, keyman policies), Section 37(1) case law, MSMED Sections 17-18 (recovery, Facilitation Council), and the
exact MSME-1 due dates.
"""
import re

CHECKED = "3 Dec 2026"

STATUTES = [
    {
        "id": "companies-2013-s42",
        "act": "Companies Act, 2013",
        "title": "Section 42: offer or invitation for subscription of securities on private placement (text substituted by the "
                 "Companies (Amendment) Act, 2017, in force from 7 August 2018)",
        "words": ("42", "private placement", "share application", "application money", "allotment", "pas-3", "pas-4"),
        "lines": [
            "Section 42(1): a company may make a private placement of securities, subject to this section.",
            "Section 42(2): only to a select group of identified persons, not more than 50 (or a higher prescribed number) in a "
            "financial year, leaving out qualified institutional buyers and employees under an ESOP.",
            "Section 42(3): the offer and application are in the prescribed form, sent to identified persons whose names are "
            "recorded; no right of renunciation. Offering to more than the allowed number makes it a public offer.",
            "Section 42(4): subscription money only by cheque, demand draft or other banking channel, never cash; the company may "
            "not use the money until allotment is made and the return of allotment is filed under Section 42(8).",
            "Section 42(5): no fresh offer until earlier allotments are complete or the offer is withdrawn or abandoned.",
            "Section 42(6): allot within 60 days of receiving the application money; if not, refund within 15 days after those 60 "
            "days; money not refunded then carries interest at 12% a year from the 61st day. The application money must be kept "
            "in a separate bank account in a scheduled bank and used only for allotment or for repayment.",
            "Section 42(7): no public advertisement, media, marketing or distribution channels or agents to tell the public "
            "about the offer.",
            "Section 42(8): return of allotment filed with the Registrar within 15 days of allotment (Form PAS-3, Rule 14).",
            "Section 42(9): late return of allotment: penalty of Rs 1,000 for each day of default, up to Rs 25,00,000 (25 lakh), "
            "on the company, its promoters and directors.",
            "Section 42(10): penalty for making an offer or accepting money in contravention of the section: up to the amount "
            "raised through the private placement or Rs 2,00,00,000 (2 crore), whichever is lower, on the company, its promoters "
            "and directors; and the company must refund all money with interest as in Section 42(6) within 30 days of the "
            "penalty order. (The pre-2018 text said 'whichever is higher'; that is no longer the law.)",
            "Section 42(11): a private placement that does not comply with Section 42(2) is treated as a public offer.",
            "Section 42 says nothing about disqualification of directors; the penalties in Section 42(9) and Section 42(10) fall "
            "on the company, promoters and directors.",
        ],
        "source": "https://ca2013.com/offer-or-invitation-for-subscription-of-securities-on-private-placement/",
    },
    {
        "id": "pas-rule-14",
        "act": "Companies (Prospectus and Allotment of Securities) Rules, 2014",
        "title": "Rule 14: private placement procedure",
        "words": ("rule 14", "pas-3", "pas-4", "private placement", "allotment"),
        "lines": [
            "Rule 14 of the Companies (Prospectus and Allotment of Securities) Rules, 2014 sets the procedure for a private "
            "placement under Section 42 (offer letter, the special resolution, records of the offer).",
            "Rule 14(6): the return of allotment is filed in Form PAS-3 within 15 days of allotment.",
        ],
        "source": "https://ca2013.com/offer-or-invitation-for-subscription-of-securities-on-private-placement/",
    },
    {
        "id": "deposit-rules-2-1-c-vii",
        "act": "Companies (Acceptance of Deposits) Rules, 2014",
        "title": "Rule 2(1)(c)(vii): when share application money becomes a deposit; Rule 16: Form DPT-3",
        "words": ("deposit", "dpt-3", "share application", "application money", "rule 2", "rule 16"),
        "lines": [
            "Rule 2(1)(c)(vii) of the Companies (Acceptance of Deposits) Rules, 2014: money received towards subscription to "
            "securities, including share application money, is not a deposit; but if the securities cannot be allotted within 60 "
            "days of receiving the money and it is not refunded within 15 days after those 60 days, the amount is treated as a "
            "deposit under these Rules (without prejudice to any other action).",
            "Rule 16: every company files a return in Form DPT-3 with the Registrar by 30 June each year, as on 31 March. Form "
            "DPT-3 is used for deposits and for particulars of money received that is not treated as a deposit.",
        ],
        "source": "https://ca2013.com/rule-2-companies-acceptance-of-deposits-rules-2014/ and "
                  "https://ca2013.com/rule-16-companies-acceptance-of-deposits-rules-2014/",
    },
    {
        "id": "schedule-iii-share-application",
        "act": "Companies Act, 2013, Schedule III",
        "title": "Schedule III: where share application money is shown in the balance sheet",
        "words": ("schedule iii", "share application", "application money", "balance sheet", "current liabilit", "cash and bank",
                  "cash & bank"),
        "lines": [
            "Schedule III (Division I) balance sheet: 'Share application money pending allotment' is a separate line on the "
            "Equity and Liabilities side, for money not exceeding the issued capital that is not refundable.",
            "Schedule III (Division I), Other current liabilities include 'application money received for allotment of securities "
            "and due for refund and interest accrued thereon'.",
            "Double entry: the money received is in the bank, so the bank balance stays under Cash and bank balances as an asset. "
            "What changes is the other side: money that is due for refund is a current liability owed to the applicants (not "
            "equity), shown separately. Never tell anyone to take the cash out of assets.",
        ],
        "source": "https://ca2013.com/schedule/7501/ (Division II for Ind AS companies uses 'Other financial liabilities'; check "
                  "the exact Division II wording)",
    },
    {
        "id": "companies-2013-s185",
        "act": "Companies Act, 2013",
        "title": "Section 185: loans to directors, etc.",
        "words": ("185", "loan to director", "loans to director", "director loan", "advance to director", "guarantee"),
        "lines": [
            "Section 185(1): a company shall not, directly or indirectly, advance any loan to a director of the company (or give a "
            "guarantee or security for a loan taken by one), subject to the exceptions in Section 185(3).",
            "Section 185(2): a loan to a person in whom a director is interested is allowed only after a special resolution in "
            "general meeting (and the other conditions there).",
            "Section 185(4): penalty: the company, a fine of Rs 5,00,000 (5 lakh) to Rs 25,00,000 (25 lakh); every officer in "
            "default and the director or other person who received the loan, imprisonment up to six months or a fine of "
            "Rs 5,00,000 (5 lakh) to Rs 25,00,000 (25 lakh), or both.",
            "Loans and advances to a director are Section 185, not Section 186.",
        ],
        "source": "https://ca2013.com/185-loan-to-directors-etc/",
    },
    {
        "id": "companies-2013-s186",
        "act": "Companies Act, 2013",
        "title": "Section 186: loan and investment by company",
        "words": ("186", "inter-corporate", "investment by company", "loan and investment"),
        "lines": [
            "Section 186(2): a company shall not, directly or indirectly, give a loan to any person or body corporate, give a "
            "guarantee or security, or acquire securities of another body corporate, above 60% of its paid-up share capital, "
            "free reserves and securities premium, or 100% of its free reserves and securities premium, whichever is more.",
            "Section 186(3): above that limit only with a special resolution passed in general meeting beforehand.",
            "Section 186(13): penalty: the company, a fine of Rs 25,000 to Rs 5,00,000 (5 lakh); every officer in default, "
            "imprisonment up to two years and a fine of Rs 25,000 to Rs 1,00,000 (1 lakh).",
            "Section 186 is about loans and investments by a company generally; loans to its own directors are Section 185.",
        ],
        "source": "https://ca2013.com/186-loan-and-investment-by-company/",
    },
    {
        "id": "companies-2013-s405-msme1",
        "act": "Companies Act, 2013",
        "title": "Section 405 and Form MSME-1 (dues to micro and small suppliers)",
        "words": ("405", "msme-1", "msme 1", "msme form", "specified companies", "half-yearly", "half yearly"),
        "lines": [
            "Section 405(1): the Central Government may, by order, require companies (or a class of companies) to furnish "
            "information or statistics within the time the order specifies.",
            "Section 405(4) (as substituted by the Companies (Amendment) Act, 2020): if a company fails to comply, the company and "
            "every officer in default are liable to a penalty of Rs 20,000, and for a continuing failure a further Rs 1,000 for "
            "each day after the first, up to Rs 3,00,000 (3 lakh).",
            "Form MSME-1 is filed under the Specified Companies (Furnishing of information about payment to micro and small "
            "enterprise suppliers) Order, 2019 (22 January 2019, amended by the Amendment Order, 2024 of 15 July 2024): a "
            "half-yearly return by companies that have payments pending to micro or small enterprises for more than 45 days from "
            "the date of acceptance or deemed acceptance of the goods or services.",
            "The MSME-1 filing due dates are set in that Order; they are not in this checked text, so look them up on mca.gov.in "
            "before stating them.",
        ],
        "source": "https://ca2013.com/405-power-of-central-government-to-direct-companies-to-furnish-information-or-statistics/ "
                  "and the MCA amendment notification of 15 July 2024 (Form MSME-1)",
    },
    {
        "id": "msmed-2006",
        "act": "Micro, Small and Medium Enterprises Development Act, 2006",
        "title": "MSMED Act: Sections 2(b), 15, 16, 22, 23 (payment to micro and small suppliers)",
        "words": ("msmed", "msme", "micro", "small enterprise", "supplier", "appointed day", "section 15", "section 16",
                  "section 22", "section 23", "delayed payment"),
        "lines": [
            "Section 15 of the MSMED Act, 2006: the buyer pays a micro or small supplier on or before the date agreed in writing, "
            "and the agreed period can never be more than 45 days from the day of acceptance or deemed acceptance. With no "
            "written agreement, payment is due before the appointed day, that is within 15 days of acceptance.",
            "Section 2(b) of the MSMED Act: the appointed day is the day after 15 days from the day of acceptance or deemed "
            "acceptance of the goods or services. Acceptance is the day of delivery (or, if the buyer objects in writing within "
            "15 days, the day the objection is removed); with no written objection in 15 days, delivery is deemed acceptance.",
            "Section 16 of the MSMED Act: on late payment the buyer pays compound interest with monthly rests at three times the "
            "bank rate notified by the Reserve Bank, from the appointed day or the day after the agreed date, whatever any "
            "agreement says.",
            "Section 22 of the MSMED Act: a buyer whose accounts are audited must show in its annual accounts the principal and "
            "interest unpaid to micro and small suppliers at year end, interest paid under Section 16, late payments made in the "
            "year, and interest accrued and still unpaid.",
            "Section 23 of the MSMED Act: interest payable or paid under the Act is not deductible in computing income under the "
            "Income-tax Act, 1961.",
            "Section 27(2) of the MSMED Act: a buyer who does not comply with Section 22 is punishable with a fine of not less "
            "than Rs 10,000.",
            "There is no 60-day period in Section 15: it is 15 days without a written agreement and at most 45 days with one.",
        ],
        "source": "https://indiankanoon.org/doc/352833/",
    },
    {
        "id": "income-tax-1961-s43b-h",
        "act": "Income-tax Act, 1961",
        "title": "Section 43B(h): payments to micro and small enterprises (assessment year 2024-25 onwards)",
        "words": ("43b", "43b(h)", "msme", "micro", "small enterprise", "supplier", "deduction"),
        "lines": [
            "Section 43B(h) of the Income-tax Act, 1961 (Finance Act, 2023; assessment year 2024-25 onwards): any sum payable by "
            "the assessee to a micro or small enterprise beyond the time limit in Section 15 of the MSMED Act (15 days, or at "
            "most 45 days with a written agreement) is allowed as a deduction only in the year it is actually paid. The proviso "
            "to Section 43B (paid by the return due date) does not apply to it.",
            "Section 43B(h) does not cover medium enterprises. Per a Ministry office memorandum of 1 September 2021, an enterprise "
            "registered only for trading is not treated as a supplier for Section 15 and Section 43B(h).",
            "From tax year 2026-27 the Income-tax Act, 2025 applies, with different section numbers: this entry is the 1961 Act "
            "only; look up the 2025 Act section before citing it.",
        ],
        "source": "CBDT Circular No. 1/2024 and the Finance Bill 2023 Explanatory Memorandum, as quoted at "
                  "https://www.taxmann.com/post/blog/faqs-liability-of-buyer-u-s-15-of-msmed-act-to-make-timely-payments-to-mse-suppliers/",
    },
    {
        "id": "sebi-cra-1999",
        "act": "SEBI (Credit Rating Agencies) Regulations, 1999",
        "title": "SEBI (Credit Rating Agencies) Regulations, 1999",
        "words": ("credit rating", "cra", "sebi"),
        "lines": [
            "The SEBI (Credit Rating Agencies) Regulations, 1999 (dated 7 July 1999, as amended) govern credit rating agencies. "
            "There are no 2009 CRA Regulations.",
        ],
        "source": "https://www.sebi.gov.in/legal/regulations/jul-1999/sebi-credit-rating-agencies-regulations-1999_18745.html",
    },
]

NOT_COVERED = ("Not in Smara's checked law set. Search for it, OPEN the official page or the Act text with browser_step "
               "(action text) and read it before you cite a section, rule, period or amount. A search snippet is not the Act.")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").lower().replace("&", " & "))


def find(query: str) -> list[dict]:
    """Entries whose words appear in the query, best match first. A bare section number ("185", "42(6)") matches its section."""
    q = _norm(query)
    numbers = set(re.findall(r"\b(\d{1,3}[a-z]?)\b", q))
    scored = []
    for entry in STATUTES:
        score = sum(2 if w in numbers else 1 for w in entry["words"] if w in numbers or (not w.isdigit() and w in q))
        if score:
            scored.append((score, entry))
    return [e for _, e in sorted(scored, key=lambda s: -s[0])][:4]


async def law_lookup(app, ctx, args: dict) -> dict:
    query = " ".join(str(args.get("query", "")).split())[:300]
    if len(query) < 2:
        return {"error": "query is too short: name the Act and section, or the topic (e.g. 'share application money', 'MSME payment')"}
    hits = find(query)
    if not hits:
        return {"query": query, "found": [], "next": NOT_COVERED}
    return {"query": query, "checked": CHECKED,
            "found": [{"act": e["act"], "title": e["title"], "text": e["lines"], "source": e["source"]} for e in hits],
            "next": ("Quote section numbers, periods and amounts only from this text, and name its source. For anything it does "
                     "not cover, open the official page with browser_step before citing it. This is a summary of the Act text; for "
                     "a report, the reader still checks it against the Act.")}
