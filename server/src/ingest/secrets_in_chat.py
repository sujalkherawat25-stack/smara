"""Passwords, PINs, one-time codes and card numbers pasted into the chat are hidden before anything keeps them.

Smara never needs them in chat: a site's sign-in, code or payment is done by the person themselves (on their PC, or later
through a sign-in link). A message is cleaned before it reaches the chat log, the agent or memory; what was hidden is
named in brackets so the agent can say so. A code the PC is waiting for is taken earlier (pc_tasks.capture_otp) and never
gets here. Postal PIN codes, amounts and sign-in codes for Smara for Windows (letters and a dash) are left alone.
"""
from __future__ import annotations

import re

_LEAD = r"(?:\s+(?:is|are|hai|h)\s+|\s*(?::|=|->|-)\s*|\s+)"
_SAID = r"(?:\s+(?:is|hai|h)\s+|\s*(?::|=|->)\s*)"          # "password is x", "pwd: x": whatever follows is the secret
PATTERNS = (
    ("password", re.compile(r"\b(pass\s?word|passwd|pwd|paswd|passcode)\b" + _SAID + r"(\S{3,64})", re.I)),
    # "password Hunter2@x" with no "is": only a word that looks like a password (a digit or a symbol in it)
    ("password", re.compile(r"\b(pass\s?word|passwd|pwd|paswd|passcode)\b\s+(?!\[)((?=\S*[\d@#$%^&*!?_.~-])\S{4,64})", re.I)),
    ("PIN", re.compile(r"\b((?:upi|atm|card|m)\s?pin|\bpin)\b(?!\s*code)" + _LEAD + r"(\d{4,6})\b", re.I)),
    ("one-time code", re.compile(r"\b(otp|one[\s-]?time\s(?:pass(?:word)?|code)|verification\scode|security\scode)\b" + _LEAD + r"(\d{4,8})\b", re.I)),
    # "482913 is the otp": the number first
    ("one-time code", re.compile(r"(?<![\d.,-])()(\d{4,8})(?=\s*(?:(?:is|hai|h|-|:|=)\s*)?(?:(?:the|my|your|ye|yeh)\s+)?(?:otp|one[\s-]?time\s(?:password|code)|"
                                 r"verification\scode|security\scode)\b)", re.I)),
    ("CVV", re.compile(r"\b(cvv|cvc)\b" + _LEAD + r"(\d{3,4})\b", re.I)),
)
CARD = re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


FILE_PASSWORD_ASK = re.compile(r"password", re.I)
FILE_WORDS = re.compile(r"\b(pdf|file|statement|document|excel|sheet|zip)\b", re.I)


def asked_for_file_password(last_smara_message: str) -> bool:
    """Smara's last message asked for the password of a file the person sent (a locked bank statement): the answer is
    needed to open it, so a password in the reply is not hidden."""
    text = last_smara_message or ""
    return bool(FILE_PASSWORD_ASK.search(text) and FILE_WORDS.search(text))


def hide(text: str, keep_password: bool = False) -> tuple[str, list[str]]:
    """The message with secrets replaced by '[<kind> hidden]', and the kinds hidden (empty when nothing was)."""
    found: list[str] = []
    out = text or ""
    for kind, pattern in PATTERNS:
        if keep_password and kind == "password":
            continue
        def swap(m, kind=kind):
            found.append(kind)
            return m.group(0)[: m.start(2) - m.start(0)] + f"[{kind} hidden]"
        out = pattern.sub(swap, out)

    def card(m):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            found.append("card number")
            return "[card number hidden]"
        return m.group(0)
    out = CARD.sub(card, out)
    return out, list(dict.fromkeys(found))


def without_codes(text: str) -> str:
    """Text for the PC with any one-time code taken out: a code works once and for minutes, so one carried in a task is always
    old (19 Dec 2026: the PC typed a 12-minute-old code from the task instead of asking for the new one)."""
    out = text or ""
    for kind, pattern in PATTERNS:
        if kind == "one-time code":
            out = pattern.sub(lambda m: m.group(0)[: m.start(2) - m.start(0)] + "[old code removed: ask the owner for a fresh one]", out)
    return out


def note(kinds: list[str]) -> str:
    """Added to the cleaned message, so the agent knows and can tell the person."""
    return (f" [Smara hid the {', '.join(kinds)} in this message and did not keep it. Never ask for or repeat a password, PIN, "
            "code or card number in chat; the person types those only on the site itself.]")
