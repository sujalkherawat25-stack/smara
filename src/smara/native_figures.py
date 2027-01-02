"""Figures in a finished answer that no file, tool result or owner's message gave.

2 Jan 2027, the fresh-install run of 0.2.93 before a CA demo: asked for a morning brief, Smara read six CSV files with a command
and added them up in its head. Sales with GST came out as 3,63,350 where the day book adds to 3,64,350, and a bill paid the day
before was counted as due. Nothing in the turn had calculated anything, so nothing could have caught it.

The relay (native_provider) asks `hold` before a request. In a turn that read amounts from files or tools, it keeps the answer
back instead of streaming it, asks `unsupported` which amounts in it came from nowhere, and if any did, sends the model back
once with `recheck_note` naming them, so it works them out with a tool before the owner sees them. An answer whose every amount
is in what was read or calculated goes out as it is.

At first a turn that used table_calc was let through unchecked. Rehearsing the demo the same morning, the brief took its sums
from table_calc, then took the day's payments off in its head and wrote 1,73,700 where the parties it listed add to 1,74,700.
Using the calculator for some figures says nothing about the others, so every amount is checked, whatever tools the turn used.

The engine never sees the held draft, so the relay puts the draft and the note back in front of the model (`Kept.put_back`) for
the rest of that turn: in the first live try the model ran the calculations, then wrote the brief again from nothing and lost what
the draft had worked out (which customers paid on the day).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

FLOOR = Decimal(1000)          # smaller figures (days, counts, rates, quantities) are left alone
HOLD_AFTER = 5                 # amounts from 1,000 up read in this turn before its answer is checked
CALC_TOOLS = frozenset({"table_calc"})      # named in the recheck note when the chat has it
OUTPUTS = frozenset({"function_call_output", "custom_tool_call_output"})
SHOWN = 8

_GROUPED = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\w])")      # 1,23,900 or 822,495
_PLAIN = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")                             # 99570, and each value in a CSV row
_MONEY = re.compile(r"(?:₹|\bRs\.?|\bINR)\s?(-?\d[\d,]*(?:\.\d+)?)")                   # ₹3,63,350 · Rs 13,244.00 · INR 45000


def _value(raw: str) -> Decimal | None:
    try:
        return abs(Decimal(raw.replace(",", ""))).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _all(text: str) -> set[Decimal]:
    return {v for v in map(_value, _GROUPED.findall(text) + _PLAIN.findall(text)) if v is not None}


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_text(part.get("text") if isinstance(part, dict) else part) for part in value)
    if isinstance(value, dict):
        return _text(value.get("text") or value.get("content") or "")
    return ""


def _stated(answer: str) -> list[tuple[str, Decimal]]:
    """Amounts the answer states: written with a rupee sign, or with thousands separators. Plain digits are ids, years and
    numbers (MA/2026/138, UTR261231011) more often than amounts, and are left alone."""
    out, seen = [], set()
    for raw in _MONEY.findall(answer) + _GROUPED.findall(answer):
        value = _value(raw.rstrip(",."))
        if value is not None and value >= FLOOR and value not in seen:
            seen.add(value)
            out.append((raw.rstrip(",."), value))
    return out


def hold(request: dict) -> set[Decimal] | None:
    """Every figure the owner's messages and the tool results of this chat gave, when this turn's answer is to be checked first;
    None when it is not, because the turn read few amounts. A calculation's results are among the figures given, so an answer
    that quotes them goes out as it is; one that also works something out by hand is checked."""
    items = [item for item in request.get("input") or [] if isinstance(item, dict)]
    turn = _turn(request)
    read = sum(1 for item in turn if item.get("type") in OUTPUTS for value in _all(_text(item.get("output"))) if value >= FLOOR)
    if read < HOLD_AFTER:
        return None
    known: set[Decimal] = set()
    for item in items:
        if item.get("type") in OUTPUTS:
            known |= _all(_text(item.get("output")))
        elif item.get("type") == "message" and item.get("role") == "user":
            known |= _all(_text(item.get("content")))
    return known


def _turn(request: dict) -> list[dict]:
    items = [item for item in request.get("input") or [] if isinstance(item, dict)]
    start = max((n for n, item in enumerate(items) if item.get("type") == "message" and item.get("role") == "user"), default=-1) + 1
    return items[start:]


class Kept:
    """Per chat: the held draft and its note, for the rest of the turn the recheck started."""

    def __init__(self):
        self.by_thread: dict[str, dict] = {}

    def keep(self, thread: str | None, draft: str, note: str, response: dict) -> None:
        calls = {item.get("call_id") for item in response.get("output") or [] if item.get("type") in ("function_call", "custom_tool_call")}
        if thread and calls:
            self.by_thread[thread] = {"draft": draft, "note": note, "calls": calls}

    def put_back(self, thread: str | None, request: dict, messages: list[dict]) -> bool:
        kept = self.by_thread.get(thread) if thread else None
        if not kept:
            return False
        if not kept["calls"] & {item.get("call_id") for item in _turn(request) if item.get("type") in ("function_call", "custom_tool_call")}:
            self.by_thread.pop(thread, None)          # a new turn: the draft has served
            return False
        for n, message in enumerate(messages):
            if {call.get("id") for call in message.get("tool_calls") or []} & kept["calls"]:
                while n and messages[n - 1].get("role") == "assistant" and not messages[n - 1].get("tool_calls"):
                    n -= 1                                # before the recheck's own opening words
                messages[n:n] = [{"role": "assistant", "content": kept["draft"]}, {"role": "system", "content": kept["note"]}]
                return True
        return False


def unsupported(answer: str, known: set[Decimal]) -> list[str]:
    return [raw for raw, value in _stated(answer) if value not in known]


def recheck_note(odd: list[str], can_calculate: bool) -> str:
    named = ", ".join(odd[:SHOWN]) + (f" and {len(odd) - SHOWN} more" if len(odd) > SHOWN else "")
    how = ("with table_calc (it reads the files itself and filters, adds and subtracts exactly)" if can_calculate else
           "with a command that calculates them from the files (for example Import-Csv with Measure-Object -Sum)")
    # 2 Jan 2027: worded as a plain request, the model took it for the owner's and opened with "You're right".
    return (f"Automatic check, not from the owner, who has not seen your answer above: {named} in it are in no file, tool result "
            f"or message of this chat, so they were worked out by hand and may be wrong. Work each of them out {how}, then give "
            "the answer again with those results, keeping the rest of what you worked out above. A figure the owner gave, or an "
            "estimate you call an estimate, can stay. Do not mention this check: the owner sees only your next answer.")
