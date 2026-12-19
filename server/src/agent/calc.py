"""calculate: exact arithmetic for money questions, so the agent does not work a multi-step sum out in its head.

A fast model that thinks briefly gets a sum like 'Rs 84,500, 2.5% discount, then 5% GST' wrong now and then (86,500.31 for 86,506.88), and an
accountant stops trusting every figure after one slip. The tool takes ONE expression, evaluates it with exact decimals (never floats), and returns
the result at full precision and rounded. It parses the expression itself: numbers, + - * / ** %, brackets; nothing else is ever executed.
"""
import ast
import re
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation

from src.agent.ca_reports import rs

MAX_CHARS = 300
MAX_NODES = 80
BINARY = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b, ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b, ast.Mod: lambda a, b: a % b}


def clean(expression: str) -> str:
    """'84,500 x (1 - 2.5%) x 1.05' -> '84500*(1-(2.5/100))*1.05': thousands commas, Rs, x or the multiplication sign, ^ and a percent sign are accepted."""
    e = str(expression or "").strip().replace("×", "*").replace("÷", "/").replace("^", "**").replace("₹", "")
    e = re.sub(r"(?i)\brs\.?|\binr\b", "", e)
    e = re.sub(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])", "*", e)
    e = e.replace(",", "").replace("_", "")
    e = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", e)
    return re.sub(r"\s+", "", e)


def _eval(node, count: list) -> Decimal:
    count[0] += 1
    if count[0] > MAX_NODES:
        raise ValueError("the expression is too long")
    if isinstance(node, ast.Expression):
        return _eval(node.body, count)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return Decimal(str(node.value))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        v = _eval(node.operand, count)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Pow):
            base, power = _eval(node.left, count), _eval(node.right, count)
            if power != power.to_integral_value() or not (-10 <= power <= 10):
                raise ValueError("a power must be a whole number from -10 to 10")
            return base ** int(power)
        op = BINARY.get(type(node.op))
        if op:
            return op(_eval(node.left, count), _eval(node.right, count))
    raise ValueError("only numbers, + - * / ** %, and brackets are allowed")


def evaluate(expression: str) -> Decimal:
    e = clean(expression)
    if not e or len(e) > MAX_CHARS:
        raise ValueError("give one arithmetic expression, for example 84500*(1-2.5%)*(1+5%)")
    try:
        return _eval(ast.parse(e, mode="eval"), [0])
    except SyntaxError:
        raise ValueError(f"could not read the expression '{e[:80]}'")
    except (DivisionByZero, InvalidOperation):
        raise ValueError("division by zero, or a number that is too large")


def plain(d: Decimal) -> str:
    s = format(d.normalize(), "f") if d == d.to_integral_value() or abs(d) < Decimal("1e15") else str(d)
    return s


# ---- clock times and dates. 15 Dec 2026, a real chat: "I reach the stop in about an hour" (asked at 5:08 PM) plus 40-50 minutes
# to the venue was given as "7:15-7:50 PM" (it is 6:48-6:58 PM), and at 12:36 PM the person was told they "landed yesterday"
# for a 3:20 PM flight that day. Sums of times and dates are done here, like money, never in the model's head.
_CLOCK = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*$", re.I)
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*(d|day|days|h|hr|hrs|hour|hours|m|min|mins|minute|minutes)\b", re.I)
_DATE = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2}))?\s*$")
_UNIT = {"d": 1440, "day": 1440, "days": 1440, "h": 60, "hr": 60, "hrs": 60, "hour": 60, "hours": 60}


def _minutes(text: str) -> int | None:
    """'1h 30min' -> 90; 'now'-free durations only."""
    found = _DURATION.findall(text)
    if not found or _DURATION.sub("", text).strip(" ,and"):
        return None
    return round(sum(float(n) * _UNIT.get(u.lower(), 1) for n, u in found))


def _clock(text: str):
    m = _CLOCK.match(text)
    if not m or (":" not in text and not m[3]):
        return None
    h, mi, ampm = int(m[1]), int(m[2] or 0), (m[3] or "").lower()
    if mi > 59 or h > 23 or (ampm and not 1 <= h <= 12):
        raise ValueError(f"'{text.strip()}' is not a clock time")
    if ampm:
        h = h % 12 + (12 if ampm == "pm" else 0)
    return h * 60 + mi


def _show(total: int) -> str:
    day, rest = divmod(total, 1440)
    h, m = divmod(rest, 60)
    twelve = f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"
    return f"{h:02d}:{m:02d} ({twelve})" + (f", {day:+d} day" + ("s" if abs(day) != 1 else "") if day else "")


def time_sum(expression: str) -> dict | None:
    """'17:08 + 1h + 45min', '4:32 PM + 1.5 hours', '18:00 - 17:08', '2026-12-15 - 2026-12-14', '2026-12-15 + 8 days'.
    None when the expression has no clock time or date in it (then it is ordinary arithmetic)."""
    import datetime as _dt
    e = str(expression or "").strip()
    if not (re.search(r"\d:\d\d|\d\s*(am|pm)\b|\d{4}-\d{1,2}-\d{1,2}", e, re.I)
            or (_DURATION.search(e) and not re.search(r"[*/%(]", e))):
        return None
    parts = re.split(r"\s+([+-])\s+|\s*(\+)\s*", e)      # a minus needs spaces round it, so a date's own dashes stay
    terms, signs = [], ["+"]
    for p in parts:
        if p in ("+", "-"):
            signs.append(p)
        elif p and p.strip():
            terms.append(p.strip())
    if len(terms) != len(signs) or len(terms) > 8:
        raise ValueError("write it as times, dates and durations joined by + or -, e.g. 17:08 + 1h + 45min")
    kinds = []
    for t in terms:
        if (d := _DATE.match(t)):
            kinds.append(("date", _dt.datetime(int(d[1]), int(d[2]), int(d[3]), int(d[4] or 0), int(d[5] or 0))))
        elif (c := _clock(t)) is not None:
            kinds.append(("clock", c))
        elif (n := _minutes(t)) is not None:
            kinds.append(("minutes", n))
        else:
            raise ValueError(f"could not read '{t}' as a time (17:08 or 5:08 PM), a date (2026-12-15) or a duration (1h 30min)")
    first, rest = kinds[0], list(zip(signs[1:], kinds[1:]))
    if first[0] == "date":
        if len(rest) == 1 and rest[0][1][0] == "date" and rest[0][0] == "-":
            diff = first[1] - rest[0][1][1]
            mins = int(diff.total_seconds() // 60)
            return {"result": f"{diff.days} day{'' if abs(diff.days) == 1 else 's'}" if mins % 1440 == 0 else f"{mins // 60} h {mins % 60} min",
                    "days": diff.days, "minutes": mins}
        when = first[1]
        for sign, (kind, v) in rest:
            if kind != "minutes":
                raise ValueError("to a date add or take away durations (8 days, 2 h), or take one date from another")
            when += _dt.timedelta(minutes=v if sign == "+" else -v)
        return {"result": when.strftime("%a %d %b %Y") + ("" if when.hour == when.minute == 0 else when.strftime(", %H:%M (%I:%M %p)")),
                "date": when.strftime("%Y-%m-%d")}
    if first[0] == "clock":
        if len(rest) == 1 and rest[0][1][0] == "clock" and rest[0][0] == "-":
            gap = (first[1] - rest[0][1][1]) % 1440
            return {"result": f"{gap // 60} h {gap % 60} min", "minutes": gap}
        total = first[1]
        for sign, (kind, v) in rest:
            if kind != "minutes":
                raise ValueError("to a clock time add or take away durations (45min, 1h 30min); for the gap between two times use 18:00 - 17:08")
            total += v if sign == "+" else -v
        return {"result": _show(total)}
    total = sum((v if s == "+" else -v) for s, (k, v) in zip(signs, kinds) if k == "minutes")
    if any(k != "minutes" for k, _ in kinds):
        raise ValueError("start with the clock time or date, then add durations")
    return {"result": f"{total // 60} h {total % 60} min", "minutes": total}


async def calculate(app, ctx, args: dict) -> dict:
    try:
        timed = time_sum(args.get("expression"))
    except ValueError as e:
        return {"error": str(e)}
    if timed is not None:
        return {"expression": str(args.get("expression"))[:MAX_CHARS], **timed,
                "next": "Quote this time or date; never work it out yourself. For a range (40-50 min) calculate each end."}
    try:
        value = evaluate(args.get("expression"))
    except ValueError as e:
        return {"error": str(e)}
    places = args.get("round_to")
    q2 = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    out = {"expression": clean(args.get("expression")), "result": plain(value), "to_2_decimals": str(q2), "to_whole_rupees": str(whole),
           "in_rupees": rs(float(q2))}
    if isinstance(places, int) and 0 <= places <= 6:
        out["rounded"] = str(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    out["next"] = ("Quote this result; never redo the arithmetic in your head. It is only as right as the expression you wrote. Say what the "
                   "figure is (for example 'after 2.5% discount and 5% GST').")
    return out
