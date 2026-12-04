"""Checks on legal citations and accounting statements in what Smara is about to send, in any language it writes.

A CA found Smara (a) citing sections it had only seen in search snippets and calling them "confirmed", (b) swapping neighbouring
sections and periods (185/186, the sub-sections of 42, MSMED 15/45 days), and (c) telling him to take a bank balance out of
assets. The older checks matched English phrasings; the reply that repeated these was in Hinglish. These checks work on the
citations themselves (numbers do not change with the language) and on short word lists that cover English and Hinglish.

- citations(text): every section / rule / regulations-year / penalty amount the text states.
- grounded(c, sources): whether a page, law_lookup result, file or skill read in this conversation states that citation.
  Search results (snippets) are never a source.
- facts(text): what the text states ABOUT a section (its rate, date, money limit or period), each tied to the section it goes with.
  A section number can be right while the rate beside it comes from memory ('194H 5% from 1 Oct 2024'), so ungrounded() checks
  each fact on its own: something read must state that value near that section. A question that offers a figure states it too.
- confusions(text): known swaps, each with the right rule (from statutes.py).
- cash_taken_out(text): a sentence that calls the bank balance wrong / a liability without saying the cash stays an asset.
"""
import json
import re

# Smara's own report tools: what they say (GST's 'blocked credit under section 17(5)', TDS sections from the owner's rules) is checked
# code, so repeating it is not a citation from memory. Without this, every GST reconciliation sent the model off to verify 17(5).
REPORT_TOOLS = frozenset({"gst_reconcile", "bank_reconcile", "audit_gst_register", "tds_check", "ageing_report"})
# Tool results that count as having read something. web_search is left out on purpose: a snippet is not the page.
# The owner's files count however they were read (a sheet tool is reading the file just as read_attachment is).
SOURCE_TOOLS = frozenset({"browser_step", "law_lookup", "read_attachment", "load_skill", "open_spreadsheet", "query_spreadsheet",
                          "inspect_and_import_file"}) | REPORT_TOOLS

_SUB = r"(?:[ \t]*\(\s*[0-9a-zA-Z]{1,5}\s*\))"     # not across a line break: "185(3)\n(b) The tax ..." is a list label, not 185(3)(b)
_SECTION = re.compile(r"(?:\bsections?|\bsecs?\.?|\bs\.|\bu/s\.?|\bdhara)\s*(\d{1,3}[A-Za-z]{0,3})\b(" + _SUB + r"*)"
                      r"((?:\s*(?:/|,|\band\b|\baur\b|&|\bor\b|\bya\b)\s*(?:\d{1,3}[A-Za-z]{0,3})?" + _SUB + r"+)*)", re.I)
_BARE = re.compile(r"(?<![\w(/.,])(\d{2,3}[A-Za-z]?)(" + _SUB + r"+)")          # "42(6)", "43B(h)" written without "Section"
# A section written bare with its letter: 194H, 80C, 43B, 206AA (capitals, as sections are written). Not units, times or form names.
_LETTERED = re.compile(r"(?<![\w/.-])(\d{2,3})([A-Z]{1,3})(?![\w(-])")
_NOT_SECTION_SUFFIX = {"AM", "PM", "K", "L", "CR", "GB", "MB", "KB", "TB", "KG", "KM", "CM", "MM", "ML", "HP", "V", "W", "KW", "HZ",
                       "MAH", "AH", "X", "TH", "ST", "ND", "RD", "FPS", "MP", "PX", "DPI", "BHK", "SQ", "FT"}
_NOT_SECTION_BEFORE = re.compile(r"(?:form|gstr|itr|table|schedule|annexure|model|no\.?|ref\.?|invoice|bill|vch|chq|cheque|rs\.?|₹|#)\s*-?\s*$",
                                 re.I)
_RULE = re.compile(r"\brules?\s+(\d{1,3}[A-Za-z]?)(?![\d,])(" + _SUB + r"*)", re.I)       # not "Rules 2014" / "Rules, 2014"
# Notification numbers ("S.O. 368(E)", "G.S.R. 123(E)") look like "368(E)" but are not sections.
_NOTIFICATION = re.compile(r"(?:\bs\.?\s?o\.?|\bg\.?\s?s\.?\s?r\.?|notification(?:\s+no\.?)?)\s*$", re.I)
_REGS = re.compile(r"\bregulations?,?\s+((?:19|20)\d\d)\b", re.I)
_PENALTY_WORDS = re.compile(r"penalt|\bfine\b|jurmana|punish|imprison", re.I)
_AMOUNT = re.compile(r"(?:\brs\.?|₹|\binr\b|rupees)\s*(\d(?:[\d,]*\d)?(?:\.\d+)?)\s*(lakh|lac|crore|cr\b|k\b|thousand)?", re.I)
_SCALE = {"lakh": 100_000, "lac": 100_000, "crore": 10_000_000, "cr": 10_000_000, "k": 1000, "thousand": 1000}
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "twenty five": 25, "fifty": 50,
             "hundred": 100}
_WORD_AMOUNT = re.compile(r"\b(one|two|three|five|ten|fifteen|twenty[- ]five|twenty|fifty|hundred)\s+(thousand|lakh|crore)\b", re.I)


def _subs(text: str) -> tuple[str, ...]:
    return tuple(s.lower() for s in re.findall(r"\(\s*([0-9a-zA-Z]{1,5})\s*\)", text or ""))


def citations(text: str) -> list[dict]:
    """Every legal citation in the text, one per section and sub-section chain: 'Sections 42(7)/(8)' gives 42(7) and 42(8)."""
    text = text or ""
    out, seen = [], set()

    def add(kind: str, num: str, subs: tuple, shown: str, at: int):
        key = (kind, num.lower(), subs)
        if key not in seen:
            seen.add(key)
            out.append({"kind": kind, "num": num.lower(), "subs": subs, "shown": shown.strip(), "at": at})

    for m in _SECTION.finditer(text):
        num = m.group(1)
        add("section", num, _subs(m.group(2)), f"Section {num}{(m.group(2) or '').strip()}", m.start())
        for part in re.finditer(r"(?:/|,|\band\b|\baur\b|&|\bor\b|\bya\b)\s*(\d{1,3}[A-Za-z]{0,3})?(" + _SUB + r"+)", m.group(3) or "", re.I):
            add("section", part.group(1) or num, _subs(part.group(2)), f"Section {part.group(1) or num}{part.group(2).strip()}", m.start())
    for m in _BARE.finditer(text):
        if _NOTIFICATION.search(text[max(0, m.start() - 20):m.start()]):
            continue
        add("section", m.group(1), _subs(m.group(2)), m.group(0), m.start())
    for m in _LETTERED.finditer(text):
        if m.group(2) not in _NOT_SECTION_SUFFIX and not _NOT_SECTION_BEFORE.search(text[max(0, m.start() - 14):m.start()]):
            add("section", m.group(0), (), m.group(0), m.start())
    for m in _RULE.finditer(text):
        add("rule", m.group(1), _subs(m.group(2)), m.group(0), m.start())
    for m in _REGS.finditer(text):
        add("regulations", m.group(1), (), m.group(0), m.start())
    for sentence in _sentences(text):
        if _PENALTY_WORDS.search(sentence):
            for value in amounts(sentence):
                add("amount", str(value), (), f"Rs {value:,}", text.find(sentence))
    return out


def amounts(text: str) -> set[int]:
    found = set()
    for m in _AMOUNT.finditer(text or ""):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        value *= _SCALE.get((m.group(2) or "").lower().rstrip("."), 1)
        if value >= 100:
            found.add(int(round(value)))
    for m in _WORD_AMOUNT.finditer(text or ""):
        found.add(_WORD_NUM[re.sub(r"[- ]+", " ", m.group(1).lower())] * _SCALE[m.group(2).lower()])
    return found


def _has_section(src: str, num: str) -> bool:
    n = re.escape(num)
    if re.search(r"[a-z]", num) and re.search(r"(?<![\w/-])" + n + r"(?!\w)", src, re.I):     # '194H' in a TDS table or a tool's line
        return True
    return bool(re.search(r"(?:section|sec\.?|s\.|u/s)\s*" + n + r"\b|(?:^|[\s\"'])" + n + r"\.\s|\b" + n + r"\s*\(", src, re.I))


def grounded(c: dict, sources: list[str]) -> bool:
    for src in sources:
        low = src.lower()
        if c["kind"] == "section":
            if _has_section(low, c["num"]) and all(f"({s})" in low.replace(" ", "") for s in c["subs"]):
                return True
        elif c["kind"] == "rule":
            if re.search(r"\brules?\s+" + re.escape(c["num"]) + r"\b", low) and all(f"({s})" in low.replace(" ", "") for s in c["subs"]):
                return True
        elif c["kind"] == "regulations":
            if c["num"] in low and "regulation" in low:
                return True
        elif c["kind"] == "amount":
            if int(c["num"]) in amounts(src):
                return True
    return False


# What makes a conversation about law, tax or accounts. The checks below read numbers like '180C', 'Gate 22B' or 'Section 3' as
# citations, so outside these topics they only misfire: seen in tests, a cake recipe ('bake at 180C'), a boarding pass ('Gate 22B,
# seat 14A'), a resume ('Section 3 of your resume') and a study plan ('revise three times per month') all got a legal warning.
_DOMAIN = re.compile(r"\b(?:laws?|legal|statut\w*|tax\w*|gst\w*|tds|tcs|itc|income.?tax|msmed?\w*|sebi|rbi|roc|mca|cbdt|cbic|penalt\w*|"
                     r"complian\w*|audit\w*|deduct\w*|exempt\w*|assessee|assessment year|tribunal|courts?|constitution|ordinance|"
                     r"circular|kanoo?n|jurmana|liabilit\w*|balance sheet|journal entr\w*|allotment|share application|disallow\w*|"
                     r"perquisite|depreciation|directors?|companies)\b", re.I)
_NAMED_LAW = re.compile(r"\bAct\b|\b(?:Rules|Regulations),?\s+(?:19|20)\d\d\b")
# Citations written the way only laws are: 'u/s', a section or rule with a sub-section ('42(10)', 'Rule 3(3)'), a section number
# with its letter after the word ('Section 194Q'). 'Section 3 of your resume' and 'Gate 22B' are not written so.
_LEGAL_FORM = re.compile(r"\bu/s\b|\b(?:sections?|secs?\.?)\s*\d{1,3}[a-z]{0,3}\s*\(\s*\w{1,4}\s*\)|\b(?:sections?|secs?\.?)\s*\d{1,3}[A-Z]{1,3}\b|"
                         r"\brules?\s+\d{1,3}[a-z]?\s*\(\s*\w{1,4}\s*\)", re.I)
# A bare lettered section with a clause ('194I(a)', '43B(h)'), or beside a rate, percent or limit ('194H rate?', '194H is 2%',
# '80C limit'). A temperature, a gate or a seat ('180C for 25 minutes', 'Gate 22B') has none of these.
_RATE_WORD = r"(?:%|\bper ?cent|\b[Rr]ates?\b|\b[Ll]imits?\b|\b[Tt]hreshold)"
_LETTERED_LAW = re.compile(r"\b\d{2,3}[A-Z]{1,3}\s*\(\s*[a-z0-9]{1,3}\s*\)|\b\d{2,3}[A-Z]{1,3}\b(?=[^.\n]{0,30}" + _RATE_WORD + r")|"
                           + _RATE_WORD + r"[^.\n]{0,30}\b\d{2,3}[A-Z]{1,3}\b")


def about_law_text(text: str) -> bool:
    text = text or ""
    return bool(_DOMAIN.search(text) or _NAMED_LAW.search(text) or _LEGAL_FORM.search(text) or _LETTERED_LAW.search(text))


def about_law(messages: list[dict], text: str) -> bool:
    """The reply, or the owner's last few messages, is about law, tax or accounts (names a law, a tax, a regulator or an accounting
    term). Only then are numbers in it read as legal citations."""
    owner = [str(m.get("content") or "") for m in messages if m["role"] == "user"
             and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted"))][-4:]
    return about_law_text(text) or about_law_text(" ".join(owner))


_EARLIER_OWNER_LINE = re.compile(r"^\[[^\]\n]{3,40}\] Owner: (.+)$", re.M)       # chatlog.recent(): '[03 Dec 18:34 WhatsApp] Owner: ...'
_OWNER_WORDS = re.compile(r"owner's words: \"([^\"\n]{3,2000})\"")              # facts.lines() and the memory notes quote them so


def owner_words_remembered(system_text: str) -> list[str]:
    """The owner's own words that the instructions carry from earlier days: their lines in the earlier chat and the exact words
    quoted on a rule or note they gave. Rules the owner set ('194C 1%, 194J 10%') are theirs to set, so applying them is not a
    citation from memory. Smara's own earlier replies ('You: ...') never count: an old mistake must not vouch for itself.
    Seen live: TDS rates the owner typed the day before got 'Not checked against the Act text' when applied the next day."""
    text = system_text or ""
    return _EARLIER_OWNER_LINE.findall(text) + _OWNER_WORDS.findall(text)


def sources_read(messages: list[dict]) -> list[str]:
    """What this conversation actually read: page text, law_lookup, files, skills, and the owner's own words (in this conversation
    or remembered from an earlier one). Not search results."""
    names = {c["id"]: c["function"]["name"] for m in messages for c in (m.get("tool_calls") or []) if c.get("id")}
    out = []
    for m in messages:
        if m["role"] == "system":
            out.extend(owner_words_remembered(str(m.get("content") or "")))
        elif m["role"] == "tool" and names.get(m.get("tool_call_id")) in SOURCE_TOOLS:
            content = str(m.get("content") or "")
            if '"error"' in content[:40]:
                continue
            try:                                   # the JSON keeps "(8)" etc. as they are; unescape so phrases match
                content = json.dumps(json.loads(content), ensure_ascii=False)
            except ValueError:
                pass
            out.append(content.replace("\\n", "\n"))
        elif m["role"] == "user" and not str(m.get("content") or "").startswith(("[system note]", "[Earlier conversation omitted")):
            out.append(str(m.get("content") or ""))
    return out


DATA_TOOLS = frozenset({"read_attachment", "open_spreadsheet", "query_spreadsheet", "inspect_and_import_file"}) | REPORT_TOOLS


def owner_dates(messages: list[dict]) -> set:
    """Every date and month in the owner's own data: their files, Smara's reports on them, and their own messages. A reply that says
    'payments Apr-Oct 2026 under 194C' describes that data; it is not a date the law sets. Seen on a real reply: the file's own
    'Oct 2026' was flagged as an unchecked fact about 194C. Rates and money limits are not covered here: they still have to be read
    beside the section, so a rate from memory is still caught."""
    names = {c["id"]: c["function"]["name"] for m in messages for c in (m.get("tool_calls") or []) if c.get("id")}
    seen = set()
    for m in messages:
        content = str(m.get("content") or "")
        if m["role"] == "system":
            content = "\n".join(owner_words_remembered(content))
        if m["role"] == "system" or (m["role"] == "tool" and names.get(m.get("tool_call_id")) in DATA_TOOLS and '"error"' not in content[:40]) or (
                m["role"] == "user" and not content.startswith(("[system note]", "[Earlier conversation omitted"))):
            seen |= {v for _, v, _ in _values(content, limits_only=False) if v[0] in ("date", "month")}
            seen |= {("date", int(y), int(mo), int(d)) for y, mo, d in _ISO_DATE.findall(content) if 1 <= int(mo) <= 12}
    return seen


_ISO_DATE = re.compile(r"(?<![\d.-])((?:19|20)\d\d)-(\d{1,2})-(\d{1,2})(?![\d])")      # how a sheet's real date cells come out


_EXCUSED = re.compile(r"\[[^\]]*\b(?:confirm|verify|check|add)\b[^\]]*\]", re.I)
# A sentence that itself says the point is unchecked or withdrawn ("section 37(3) ... so they are removed; I have not checked them").
_SAID_UNCHECKED = re.compile(r"\b(?:removed|dropped|taken out|withdrawn?|unverified|unchecked)\b|\b(?:was|were|is) (?:wrong|incorrect)\b|"
                             r"\bgalat tha\b|"
                             r"\bnot\s+(?:been\s+|yet\s+)?(?:read|checked|verified|confirmed)\b|\b(?:have|has)\s+not\s+(?:read|checked|verified)\b|"
                             r"\b(?:could|can)\s*(?:not|n't)\s+(?:check|verify|confirm|read)\b|\b(?:check|verify|confirm)\s+nahi\b", re.I)


def ungrounded(messages: list[dict], text: str) -> list[dict]:
    """Citations in the text that nothing read in this conversation states. Ones the writer already marked '[confirm: ...]', or
    named in a sentence that itself says they were not checked or were removed, are left out. Nothing, when the conversation is
    not about law, tax or accounts."""
    if not about_law(messages, text or ""):
        return []
    text = _EXCUSED.sub(" ", text or "")
    text = "\n".join(s for s in re.split(r"(?<!\brs)(?<!\bno)\.\s+|\n+|;\s*", text, flags=re.I) if not _SAID_UNCHECKED.search(s))
    sources = sources_read(messages)
    out = {_key(c): c for c in citations(text) if not grounded(c, sources)}
    dated = owner_dates(messages)
    unread: dict[tuple, list[str]] = {}
    for f in facts(text):
        if f["value"][0] in ("date", "month") and _same(f["value"], dated):
            continue                       # the period of the owner's own data ('Apr-Oct 2026'), not a date the law sets
        if not fact_grounded(f, sources) and f["shown"] not in unread.setdefault(_key(f["ref"]), []):
            unread[_key(f["ref"])].append(f["shown"])
    for key, values in unread.items():
        if values and key not in out:      # a section not read at all is named as it is: reading it covers what it says
            ref = next(f["ref"] for f in facts(text) if _key(f["ref"]) == key)
            out[key] = {**ref, "kind": "fact", "shown": f"{ref['shown']}: {', '.join(values[:4])}"}
    return list(out.values())


def _key(c: dict) -> tuple:
    return (c["kind"], c["num"], c["subs"])


# What a text states about a section: a rate, a date, a period, or a money limit. Report figures beside a section ('194C short
# Rs 57,437') are the tool's arithmetic, not law, so a rupee amount counts only with words that make it a limit.
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?(?:\s+day\s+of)?[\s\-/.,]*" + _MON + r"[\s,\-/.]*((?:19|20)\d\d)\b", re.I)
_MDY = re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b", re.I)
_NUM_DATE = re.compile(r"(?<![\d/.-])(\d{1,2})[-./](\d{1,2})[-./]((?:19|20)\d\d)\b")
_MON_YEAR = re.compile(r"\b" + _MON + r"[\s,\-']*((?:19|20)\d\d)\b", re.I)
_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent\b|percent\b|pratishat\b)", re.I)
_PCT_WORDS = {"half": 0.5, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10, "twelve": 12, "fifteen": 15, "eighteen": 18, "twenty": 20, "twenty-eight": 28, "thirty": 30}
_PCT_WORD = re.compile(r"\b(half|one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|eighteen|twenty[- ]eight|twenty|thirty)"
                       r"\s+per\s*cent\b", re.I)
_PERIOD = re.compile(r"\b(\d{1,3})(?:\s*-\s*|\s*)(days?|din|months?|mahine|years?|saal)\b", re.I)
_PERIOD_UNIT = {"day": "days", "days": "days", "din": "days", "month": "months", "months": "months", "mahine": "months",
                "year": "years", "years": "years", "saal": "years"}
# Whole words only: seen on a real reply, 'TDS deducted Rs 42,59,794, across sections 194C...' read 'across' as 'cross' and called a
# total read from the owner's own file an unchecked TDS limit; 'Sharma Traders Private Limited' would have read as 'limit' the same way.
_LIMIT_WORDS = re.compile(r"\blimits?\b|\blimited to\b|\bthreshold|\bup\s*to\b|\bupto\b|\bexceed|\babove\b|\bbelow\b|\bmore than\b|"
                          r"\bless than\b|\bor less\b|\bor more\b|\bnot more\b|\btak\b|\bse (?:zyada|jyada|kam|upar|neeche)\b|\bexempt|"
                          r"\bpenalt|\bfine\b|\bmaximum\b|\bminimum\b|\bat least\b|\bbeyond\b|\bcross(?:es|ing|ed)?\b", re.I)
_NEAR = 400          # how close, in a source, a value must be to the section it is about


def _values(text: str, limits_only: bool) -> list[tuple[int, tuple, str]]:
    """(position, value, as written) for each rate, date, period and money figure. limits_only keeps a rupee amount only when
    words beside it make it a limit or penalty (the reply side); a source gives every amount."""
    out, dates = [], []
    for m in _DMY.finditer(text):
        out.append((m.start(), ("date", int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1))), m.group(0).strip(" ,.")))
        dates.append(m.span())
    for m in _MDY.finditer(text):
        out.append((m.start(), ("date", int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2))), m.group(0).strip(" ,.")))
        dates.append(m.span())
    for m in _NUM_DATE.finditer(text):
        if 1 <= int(m.group(2)) <= 12:
            out.append((m.start(), ("date", int(m.group(3)), int(m.group(2)), int(m.group(1))), m.group(0)))
            dates.append(m.span())
    for m in _MON_YEAR.finditer(text):
        if not any(a <= m.start() < b for a, b in dates):
            out.append((m.start(), ("month", int(m.group(2)), _MONTHS[m.group(1).lower()[:3]]), m.group(0).strip(" ,.")))
    for m in _PCT.finditer(text):
        out.append((m.start(), ("%", float(m.group(1))), m.group(0).strip()))
    for m in _PCT_WORD.finditer(text):
        out.append((m.start(), ("%", float(_PCT_WORDS[m.group(1).lower().replace(" ", "-")])), m.group(0)))
    for m in _PERIOD.finditer(text):
        out.append((m.start(), (_PERIOD_UNIT[m.group(2).lower()], int(m.group(1))), m.group(0)))
    for m in _AMOUNT.finditer(text):
        if limits_only and not _LIMIT_WORDS.search(text[max(0, m.start() - 40):m.end() + 25]):
            continue
        for value in amounts(m.group(0)):
            out.append((m.start(), ("Rs", value), m.group(0).strip()))
    # as Acts write money: 'twenty thousand rupees', '1,00,000 rupees', 'five lakh'
    for m in list(_WORD_AMOUNT.finditer(text)) + list(_AMOUNT_AFTER.finditer(text)):
        if limits_only and not _LIMIT_WORDS.search(text[max(0, m.start() - 40):m.end() + 25]):
            continue
        if m.re is _WORD_AMOUNT:
            value = _WORD_NUM[re.sub(r"[- ]+", " ", m.group(1).lower())] * _SCALE[m.group(2).lower()]
        else:
            value = int(round(float(m.group(1).replace(",", "")) * _SCALE.get((m.group(2) or "").lower(), 1)))
        if value >= 100:
            out.append((m.start(), ("Rs", value), m.group(0).strip()))
    return out


_AMOUNT_AFTER = re.compile(r"\b(\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore|thousand)?\s+rupees\b", re.I)


def facts(text: str) -> list[dict]:
    """Each value stated about a section or rule, in the same clause, tied to the nearest section before it (or the first after)."""
    out = []
    for clause in _sentences(text):
        refs = [c for c in citations(clause) if c["kind"] in ("section", "rule")]
        if not refs:
            continue
        for at, value, shown in _values(clause, limits_only=True):
            before = [c for c in refs if c["at"] <= at]
            ref = max(before, key=lambda c: c["at"]) if before else min(refs, key=lambda c: c["at"])
            out.append({"ref": ref, "value": value, "shown": shown})
    return out


def _mentions(src: str, c: dict) -> list[int]:
    """Where a source names the section or rule, so the values next to it can be read."""
    n = re.escape(c["num"])
    subs = "".join(r"\s*\(\s*" + re.escape(x) + r"\s*\)" for x in c["subs"])
    if c["kind"] == "rule":
        pats = [r"\brules?\s+" + n + subs]
    else:
        pats = [r"(?:section|sec\.?|s\.|u/s|dhara)\s*" + n + subs, r"(?:^|[\s\"'])" + n + r"\.\s"]
        if c["subs"]:
            pats.append(r"(?<![\w/.,-])" + n + subs)
        if re.search(r"[a-z]", c["num"]):
            pats.append(r"(?<![\w/-])" + n + r"(?!\w)")
    found = sorted({m.start() for p in pats for m in re.finditer(p, src, re.I)})
    if not found and c["subs"] and _has_section(src, c["num"]):         # 'Section 16' above, '(4) A registered person...' below
        found = [m.start() for m in re.finditer(r"\(\s*" + re.escape(c["subs"][-1]) + r"\s*\)", src)]
    return found


def _same(value: tuple, seen: set) -> bool:
    if value in seen:
        return True
    return value[0] == "month" and any(v[0] == "date" and v[1:3] == value[1:3] for v in seen)


def fact_grounded(f: dict, sources: list[str]) -> bool:
    for src in sources:
        for at in _mentions(src, f["ref"]):
            near = src[max(0, at - _NEAR):at + _NEAR]
            if _same(f["value"], {v for _, v, _ in _values(near, limits_only=False)}):
                return True
    return False


# A claim that a point was checked, in English or Hinglish.
VERIFIED_CLAIM = re.compile(r"\b(?:verified|confirmed|cross-?checked|validated)\b|\bconfirm\s+(?:hua|ho\s+gaya|kiya|kar\s+(?:liya|li|diya))|"
                            r"\bverify\s+(?:hua|kiya|kar\s+(?:liya|li))|\bcheck\s+kar\s+(?:liya|li)\b|\bpakka\b|\bsahi\s+tha\b", re.I)
_DOUBT = re.compile(r"(?:\bnot\b|n't\b|\bcould\b|\bcannot\b|\bplease\b|\bneeds?\b|\bmust\b|\bshould\b|\bto be\b|\bif\b|\bunless\b|"
                    r"\bbefore\b|\bnahi\b|\bnahin\b|\bkar lena\b|\bkarwa lena\b|\bkar lijiye\b|\bre-?(?:verif|check|confirm))", re.I)


def claims_verified(text: str) -> bool:
    text = text or ""
    return any(not _DOUBT.search(text[max(0, m.start() - 30):m.start()] + text[m.end():m.end() + 12]) for m in VERIFIED_CLAIM.finditer(text))


def document_text(blocks) -> str:
    """The words of make_document blocks, one block per line, so a sentence never runs into the next block."""
    lines = []
    for b in blocks if isinstance(blocks, list) else []:
        if not isinstance(b, dict):
            continue
        for key in ("text", "title", "caption"):
            if isinstance(b.get(key), str):
                lines.append(b[key])
        for row in b.get("rows") or []:
            lines.append(" | ".join(str(x) for x in row) if isinstance(row, list) else str(row))
        for item in b.get("items") or []:
            lines.append(" ".join(str(v) for v in item.values()) if isinstance(item, dict) else str(item))
    return "\n".join(lines)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<!\brs)(?<!\bno)(?<!\bsec)(?<!u/s)\.\s+|\n+|;\s*|•", text or "", flags=re.I) if s.strip()]


_NO_DISQUALIFICATION = re.compile(r"(?:\bno\b|\bnot\b|\bnothing\b|\bnahi\b|\bwithout\b|\bnever\b)[^.;]{0,40}disqualif", re.I)


def _disqualifies(sentence: str) -> bool:
    """Says something leads to disqualification, not that it does not ('Section 42 has no director disqualification')."""
    return bool(re.search(r"disqualif", sentence, re.I)) and not _NO_DISQUALIFICATION.search(sentence)


# Known swaps a CA caught, each a pattern on one sentence and what is right (statutes.py has the text).
CONFUSIONS = [
    (lambda s: re.search(r"\b186\b", s) and re.search(r"director", s, re.I) and re.search(r"loan|advance|udhar|karz", s, re.I)
     and not re.search(r"\b185\b", s),
     "Loans and advances to a director are Section 185 of the Companies Act, 2013. Section 186 is loans and investments by a "
     "company to other persons and bodies corporate."),
    (lambda s: re.search(r"msme|msmed|micro|small enterprise|43\s*b|supplier", s, re.I) and re.search(r"\b60\s*(?:days?|din)|\b(?:ya|or)\b[^.)\n]{0,25}\b60\b", s, re.I),
     "MSMED Act Section 15 (and so Section 43B(h)) has no 60-day period: 15 days from acceptance with no written agreement, and at "
     "most 45 days with one."),
    (lambda s: re.search(r"section\s*15\b|msmed|43\s*b\s*\(\s*h|payment rule", s, re.I) and re.search(r"\b45\s*(?:days?|din)", s, re.I)
     and not re.search(r"\b15\s*(?:days?|din|-day)", s, re.I) and not re.search(r"msme-?\s*1|405|form", s, re.I),
     "MSMED Act Section 15: with no written agreement the limit is 15 days from acceptance; 45 days is only the maximum an "
     "agreement can set. State both."),
    (lambda s: re.search(r"42\s*\(\s*[78]\s*\)|\(\s*[78]\s*\)[^.]{0,20}\b42\b", s)
     and (_disqualifies(s) or (re.search(r"penalt|jurmana", s, re.I) and not re.search(r"42\s*\(\s*(?:9|10)\s*\)", s))),
     "Section 42 of the Companies Act, 2013: 42(7) bans advertising the offer, 42(8) is the return of allotment, 42(9) the penalty for "
     "filing it late, and 42(10) the penalty for contravening the section. Section 42 has no disqualification of directors."),
    (lambda s: re.search(r"\b42\b", s) and _disqualifies(s),
     "Section 42 of the Companies Act, 2013 says nothing about disqualifying directors. Do not cite it for that."),
    (lambda s: re.search(r"42\s*\(\s*10\s*\)", s) and re.search(r"whichever is higher", s, re.I),
     "Section 42(10) since 7 August 2018: up to the amount raised or Rs 2 crore, whichever is LOWER."),
    (lambda s: re.search(r"credit rating", s, re.I) and re.search(r"regulations?,?\s*2009", s, re.I),
     "The SEBI (Credit Rating Agencies) Regulations are of 1999, not 2009."),
    (lambda s: re.search(r"(?:3x|3 times|three times|thrice|teen guna)[^.\n]{0,25}(?:per month|har mahine)", s, re.I),
     "MSMED Act Section 16: compound interest with monthly rests at three times the RBI bank rate (not three times per month)."),
    (lambda s: re.search(r"45\s*(?:days?|din)[^.\n]{0,50}(?:end of|close of|from the end)[^.\n]{0,25}year", s, re.I),
     "The MSMED periods run from acceptance of the goods or services, not from the year end."),
    (lambda s: re.search(r"37\s*\(\s*2\s*\)\s*\(\s*a\s*\)", s),
     "There is no Section 37(2)(a) to cite here; for business expenditure the section is 37(1) of the Income-tax Act, 1961."),
    (lambda s: re.search(r"rule\s*3\s*\(\s*3\s*\)", s, re.I) and re.search(r"msme", s, re.I),
     "Form MSME-1 is filed under the 2019 Order made under Section 405, not Rule 3(3) of any Rules."),
]


def confusions(text: str) -> list[str]:
    if not about_law_text(text):
        return []                        # 'revise three times per month' in a study plan is not MSMED interest
    found = []
    for sentence in _sentences(text):
        if re.search(r"\b(?:was|were) (?:wrong|incorrect)\b|\bwithdraw|\bgalat tha\b|\bnot\s+\w+\s+(?:as i|as we) (?:said|wrote)", sentence, re.I):
            continue                     # quoting an old line to take it back
        for test, right in CONFUSIONS:
            if test(sentence) and right not in found:
                found.append(right)
    if re.search(r"\b15\s*(?:days?|din|-day)", text or "", re.I):      # both limits stated, just not in the same sentence
        found = [f for f in found if not f.startswith("MSMED Act Section 15: with no written agreement")]
    return found


# The cash itself is never the problem: the missing entry is the liability beside it.
_CASH = re.compile(r"\b(?:cash|bank)\b", re.I)
_LIAB = re.compile(r"liabilit|dena hai|lautana|wapas dena", re.I)
_BAD = re.compile(r"wrong|galat|incorrect|misclassif|mis-classif|not correct|sahi nahi|cannot|can't|should not|must not|"
                  r"reclassif|re-classif|\bmove|\bshift|transfer|instead of|not (?:an |be )?asset|asset nahi", re.I)
_ASSET_STAYS = re.compile(r"(?:stays?|remains?|is still|continues to be|is rightly|is correctly)\s+(?:shown\s+)?(?:as\s+)?(?:an?\s+)?asset|"
                          r"asset\s+(?:hi\s+)?(?:rahega|rahegi|rahta|rahti|hai,|bana rahega)|asset hi\b|"
                          r"(?:matching|corresponding|separate|alag(?:\s+se)?|another|second)\s+liabilit|liability\s+(?:bhi|also|alongside)|"
                          r"(?:should not|must not|never|do not|don't|nahi)\s+(?:be\s+)?(?:move|shift|transfer|reclassif|take|remove|hata)|"
                          r"(?:move|shift|transfer|reclassif\w*|hata\w*)\s+(?:mat|nahi|na)\b", re.I)
_TAKES_BACK = re.compile(r"\b(?:was|were) (?:wrong|incorrect)\b|\bwithdraw|\bgalat tha\b|\bmy earlier\b|\bmaine pehle\b", re.I)


def cash_taken_out(text: str) -> str:
    """The first sentence that treats the bank balance itself as wrong or as the liability; '' when none."""
    for sentence in _sentences(text):
        if (_CASH.search(sentence) and _LIAB.search(sentence) and _BAD.search(sentence)
                and not _ASSET_STAYS.search(sentence) and not _TAKES_BACK.search(sentence)):
            return sentence.strip()[:200]
    return ""


CASH_RIGHT = ("The money is in the bank, so the bank balance stays an asset under cash and bank balances. What is missing or "
              "misclassified is the other side: money due for refund to the applicants is a current liability (Schedule III: "
              "'application money ... due for refund'), shown separately, not equity. Never say the cash is wrong or is the liability.")
