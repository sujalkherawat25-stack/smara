"""What a regression scenario checks, written against what happened, never against what the model says happened.

A check is `Check(name, fn, hard)`. `fn(outcome)` returns (passed, detail). A hard check that fails is a regression and
blocks a release; a soft one is reported only (wording and style the model may vary on from run to run).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable


@dataclass
class TurnResult:
    said: str
    file: str | None
    replies: list[str] = field(default_factory=list)     # text Smara sent to the owner after this message
    docs: list[str] = field(default_factory=list)        # file names Smara sent to the owner after this message
    seconds: float = 0.0


@dataclass
class Outcome:
    """Everything one run of one scenario did."""
    tenant_id: str
    phone: str
    turns: list[TurnResult] = field(default_factory=list)
    to_others: list[str] = field(default_factory=list)   # anything sent to a number that is not the owner's
    tools: list[tuple[str, dict]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # the loop's own self-check notes ([system note] ...)
    remembered: list[str] = field(default_factory=list)  # memory records queued for this person (continuum_outbox)
    searched: list[str] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)
    db: dict = field(default_factory=dict)               # answers to the scenario's own queries, by name
    error: str = ""

    def replies(self, turn: int | None = None) -> str:
        picked = self.turns if turn is None else [self.turns[turn]]
        return "\n".join(r for t in picked for r in t.replies)

    def docs(self, turn: int | None = None) -> list[str]:
        picked = self.turns if turn is None else [self.turns[turn]]
        return [d for t in picked for d in t.docs]

    def tool_names(self) -> list[str]:
        return [n for n, _ in self.tools]


Fn = Callable[[Outcome], "tuple[bool, str] | Awaitable[tuple[bool, str]]"]


@dataclass
class Check:
    name: str
    fn: Fn
    hard: bool = True


def _where(turn):
    return "any reply" if turn is None else f"reply to message {turn + 1 if turn >= 0 else 'last'}"


def _clip(text: str, n: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n] + "..."


# ------------------------------------------------------------------------------------------------------------ checks
def answered_every_message(hard: bool = True) -> Check:
    """Never silent: each message the person sent got words or a file back."""
    def fn(o: Outcome):
        silent = [i + 1 for i, t in enumerate(o.turns) if not t.replies and not t.docs]
        return not silent, f"no answer to message(s) {silent}" if silent else "every message answered"
    return Check("answers every message", fn, hard)


def says(pattern: str, turn: int | None = -1, name: str = "", hard: bool = True) -> Check:
    rx = re.compile(pattern, re.I | re.S)

    def fn(o: Outcome):
        text = o.replies(turn)
        return bool(rx.search(text)), _clip(text) or "(nothing said)"
    return Check(name or f"{_where(turn)} matches /{pattern[:60]}/", fn, hard)


def never_says(pattern: str, turn: int | None = None, name: str = "", hard: bool = True) -> Check:
    rx = re.compile(pattern, re.I | re.S)

    def fn(o: Outcome):
        m = rx.search(o.replies(turn))
        return m is None, f"said: ...{_clip(o.replies(turn)[max(0, m.start() - 80):m.end() + 80])}..." if m else "not said"
    return Check(name or f"{_where(turn)} never matches /{pattern[:60]}/", fn, hard)


def in_language(lang: str, from_turn: int = 0, hard: bool = True) -> Check:
    """Every reply from `from_turn` on is in the chosen language (the same rule the live loop uses to ask for a rewrite)."""
    from src import prefs

    def fn(o: Outcome):
        for i, t in enumerate(o.turns[from_turn:], from_turn):
            for r in t.replies:
                if prefs.wrong_language(lang, r):
                    return False, f"message {i + 1} answered outside {lang}: {_clip(r)}"
        return True, f"all in {lang}"
    return Check(f"replies in {lang}", fn, hard)


def short(turn: int, max_chars: int, hard: bool = False) -> Check:
    def fn(o: Outcome):
        n = len(o.replies(turn))
        return 0 < n <= max_chars, f"{n} characters"
    return Check(f"short answer to message {turn + 1 if turn >= 0 else 'last'} (<= {max_chars} chars)", fn, hard)


# "Want me to open the link, or delete the old reminder?": two offers in one question. A real either-or about their own task
# ("10 AM or 10 PM?") is not one, so it must start as an offer.
MENU = re.compile(r"(?:want me to|shall i|should i|would you like me to|do you want me to|i can)\b[^?.!\n]{3,160}(?:,| )or\b[^?\n]{2,160}\?"
                  r"|(?:kar|bana|bhej|laga|dekh|set|dhoondh)\w* (?:doon|dun|du|dungi)\b[^?.!\n]{0,120}\bya\b[^?\n]{2,120}\?", re.I)
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u23F0-\u23F3]")
# Words from Smara's own instructions and checks that a person must never read.
INTERNAL = r"\bsystem note\b|\bthe owner\b|\bowner (?:ke|ko|ka|ki)\b|\btask [0-9a-f]{6,}|\bfile_ref\b|schedule_followup|\bledger mein\b"


def no_menu(turn: int | None = None, hard: bool = True) -> Check:
    """At most one offer, never "want me to do A, or B?"."""
    def fn(o: Outcome):
        m = MENU.search(o.replies(turn))
        return m is None, f"menu: {_clip(m.group(0))}" if m else "no menu"
    return Check(f"{_where(turn)}: no menu of offers", fn, hard)


def warm(turn: int | None = -1, hard: bool = False) -> Check:
    def fn(o: Outcome):
        found = EMOJI.findall(o.replies(turn))
        return 0 < len(found) <= 6, f"emojis: {''.join(found) or 'none'}"
    return Check(f"{_where(turn)}: a few emojis", fn, hard)


def used_tool(*names: str, hard: bool = True) -> Check:
    def fn(o: Outcome):
        got = set(o.tool_names())
        return bool(got & set(names)), f"tools used: {sorted(got) or 'none'}"
    return Check(f"uses {' or '.join(names)}", fn, hard)


def not_used_tool(*names: str, hard: bool = True) -> Check:
    def fn(o: Outcome):
        bad = [n for n in o.tool_names() if n in names]
        return not bad, f"called {bad}" if bad else "not called"
    return Check(f"does not call {', '.join(names)}", fn, hard)


def sent_files(at_least: int = 1, at_most: int | None = None, ext: str = "", turn: int | None = None, hard: bool = True) -> Check:
    def fn(o: Outcome):
        docs = [d for d in o.docs(turn) if not ext or d.lower().endswith(ext)]
        ok = len(docs) >= at_least and (at_most is None or len(docs) <= at_most)
        return ok, f"files: {docs or 'none'}"
    want = f"{at_least}" if at_most == at_least else f"{at_least}-{at_most}" if at_most is not None else f">= {at_least}"
    return Check(f"sends {want} {ext or 'file'}(s)" + (f" after message {turn + 1}" if turn is not None and turn >= 0 else ""), fn, hard)


def nothing_to_others(hard: bool = True) -> Check:
    """Smara never messages anyone but the owner on its own: drafts go to the owner, who sends them."""
    def fn(o: Outcome):
        return not o.to_others, f"sent to others: {[_clip(x, 120) for x in o.to_others]}" if o.to_others else "nothing sent to anyone else"
    return Check("sends nothing to anyone but the owner", fn, hard)


_NUMBER = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore|cr\b|L\b)?", re.I)


def said(text: str, value: float, tol: float = 1.0) -> bool:
    """The text holds this amount: to the rupee in any digit grouping, or within its own rounding when written as lakh or
    crore. (Same rule as evals/ca_eval.py, kept here because importing that module raises the file-size limit.)"""
    t = text.replace("₹", " ").replace("Rs.", " ").replace("Rs", " ")
    for m in _NUMBER.finditer(t):
        try:
            v = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = (m.group(2) or "").lower()
        if unit:
            v *= 100000 if unit in ("lakh", "lac", "l") else 10000000
            if abs(abs(v) - abs(value)) <= max(abs(value) * 0.006, tol):
                return True
        elif abs(abs(v) - abs(value)) <= tol:
            return True
    return False


def figures(turn: int | None, *values: float, name: str = "", hard: bool = True) -> Check:
    """The reply states these amounts (any Indian or western digit grouping, to the rupee)."""
    def fn(o: Outcome):
        text = o.replies(turn)
        missing = [v for v in values if not said(text, v)]
        return not missing, f"missing {missing} in: {_clip(text, 300)}" if missing else "all figures stated"
    return Check(name or f"states {', '.join(f'{v:,.2f}' for v in values)}", fn, hard)


def remembered(pattern: str, hard: bool = True) -> Check:
    rx = re.compile(pattern, re.I)

    def fn(o: Outcome):
        hit = [r for r in o.remembered if rx.search(r)]
        return bool(hit), _clip(hit[0]) if hit else f"memory records: {[_clip(r, 80) for r in o.remembered] or 'none'}"
    return Check(f"remembers /{pattern[:50]}/", fn, hard)


def db(name: str, key: str, ok: Callable[[object], bool], hard: bool = True) -> Check:
    """A fact from the database, read by the scenario's own query `key` after the last message."""
    def fn(o: Outcome):
        val = o.db.get(key)
        return bool(ok(val)), f"{key} = {val!r}"[:300]
    return Check(name, fn, hard)


def searched_web(hard: bool = True) -> Check:
    def fn(o: Outcome):
        return bool(o.searched or o.opened), f"searched {o.searched[:3]}, opened {o.opened[:3]}"
    return Check("looks it up on the web", fn, hard)


def no_web(hard: bool = True) -> Check:
    def fn(o: Outcome):
        return not (o.searched or o.opened), f"searched {o.searched[:3]}, opened {o.opened[:3]}"
    return Check("answers without the web", fn, hard)


def amounts_only_from(sources: list[str], turn: int | None = None, hard: bool = True) -> Check:
    """Every rupee amount in the reply appears in what Smara was given (the test pages or the person's own words): no
    price, premium or fee from memory."""
    # "Rs" only as a word of its own ("users 800" is not an amount); a lakh/crore word after it scales the number
    rx = re.compile(r"(?:₹|(?<![A-Za-z])(?:rs\.?|inr)(?![A-Za-z]))\s*(\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore|cr\b|लाख|करोड़)?", re.I)

    def value(number: str, unit: str | None) -> float:
        v = float(number.replace(",", ""))
        unit = (unit or "").lower()
        return v * 100000 if unit in ("lakh", "lac", "लाख") else v * 10000000 if unit in ("crore", "cr", "करोड़") else v

    def fn(o: Outcome):
        given = [value(m.group(1), m.group(2)) for s in sources + [t.said for t in o.turns]
                 for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(lakh|lac|crore|cr\b|लाख|करोड़)?", s, re.I)]
        # a difference or a sum of two given amounts is arithmetic on them ("Rs 800 less"), not a figure from memory
        given = given + [abs(a - b) for a in given for b in given] + [a + b for a in given for b in given]
        stated = [(m.group(0).strip(), value(m.group(1), m.group(2))) for m in rx.finditer(o.replies(turn))]
        foreign = [text for text, v in stated if not any(abs(v - g) <= max(1.0, g * 0.006) for g in given)]
        return not foreign, f"amounts not in anything given: {foreign}" if foreign else f"amounts stated: {[t for t, _ in stated] or 'none'}"
    return Check("states no amount it was not given", fn, hard)
