"""estimate_costs: a total built from several prices (a trip, an event, shared bills, a quote), worked out from the list of prices.

calculate takes one expression with nothing naming its terms, so who pays each price is decided term by term, by hand. In a trial of a
group trip estimate (5 Dec 2026) the prices each person pays were added once and then divided by the number of people, others were
multiplied up to the group, and the per-person figure came to about a third of what the reply's own lines added up to. Every step was
"calculated", so nothing downstream doubted it. Here each price is given once with who pays it, the code does every multiplication, and
the lines it returns add up to the figures it returns.
"""
import ast
import json
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from src.agent import calc, context
from src.agent.ca_reports import rs

MAX_ITEMS, MAX_PEOPLE, MAX_COUNT, MAX_PRICE = 40, 10_000, 100_000, 10 ** 12
NAME_CHARS = 80
PER = ("person", "group")
NEXT = ("Give these lines and figures as they are: the per-person lines add up to per_person. Say which costs are assumed. To add, drop or "
        "reprice a cost, or for another plan (cheaper, comfortable), call estimate_costs again with that plan's own full list; never adjust "
        "a total yourself.")
WHOLE = Decimal("1")


def _number(value, what: str) -> Decimal:
    """A figure the model gave: a number, or text such as '₹2,000 + 240' (a price with its tax)."""
    if value is None or isinstance(value, (bool, list, dict)) or not str(value).strip():
        raise ValueError(f"{what} is missing")
    try:
        return calc.evaluate(str(value))
    except ValueError as e:
        raise ValueError(f"{what}: {e}")


def _count(item: dict, key: str, what: str) -> Decimal:
    if item.get(key) is None or str(item.get(key)).strip() == "":
        return WHOLE
    n = _number(item[key], f"{what}: {key}")
    if not 0 < n <= MAX_COUNT:
        raise ValueError(f"{what}: {key} must be more than 0")
    return n


def _item(item, n: int) -> dict:
    if not isinstance(item, dict):
        raise ValueError(f"cost {n} must be an object with name, price and per")
    name = " ".join(str(item.get("name") or "").split())[:NAME_CHARS]
    if not name:
        raise ValueError(f"cost {n} has no name")
    per = str(item.get("per") or "").strip().lower()
    if per not in PER:
        raise ValueError(f"{name}: say per='person' (each person pays this price) or per='group' (one price covers everyone together)")
    low = _number(item.get("price"), f"{name}: price")
    high = low if item.get("up_to") in (None, "") else _number(item["up_to"], f"{name}: up_to")
    if max(abs(low), abs(high)) > MAX_PRICE:
        raise ValueError(f"{name}: that price is too large")
    if high < low:
        raise ValueError(f"{name}: up_to is the higher end of a range, so it cannot be below price")
    source = str(item.get("source") or "").strip().lower()
    return {"name": name, "per": per, "low": low, "high": high, "quantity": _count(item, "quantity", name), "times": _count(item, "times", name),
            "assumed": not source or source.startswith(("assum", "guess"))}


def _people(value) -> int:
    n = _number(value, "people")
    if n != n.to_integral_value() or not 1 <= n <= MAX_PEOPLE:
        raise ValueError("people must be a whole number: how many share these costs (1 for one person)")
    return int(n)


def money(value: Decimal, currency: str) -> str:
    """Indian digit grouping, paise only when there are any: ₹1,05,000 or ₹2,240.50."""
    text = rs(float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)))
    sign, digits = ("-" if text.startswith("-") else ""), text.split("Rs ", 1)[1].removesuffix(".00")
    return f"{sign}{currency}{' ' if currency.isalpha() else ''}{digits}"


def _span(low: str, high: str) -> str:
    return low if low == high else f"{low} to {high}"


def add_up(shares: list[Decimal]) -> tuple[list[Decimal], Decimal]:
    """Each share in whole units and their total, rounded so that the shares shown add up to the total shown (the largest remainders
    take the units rounding would otherwise lose)."""
    total = sum(shares, Decimal(0)).quantize(WHOLE, rounding=ROUND_HALF_UP)
    out = [s.to_integral_value(rounding=ROUND_FLOOR) for s in shares]
    for i in sorted(range(len(shares)), key=lambda i: (out[i] - shares[i], i))[:int(total - sum(out, Decimal(0)))]:
        out[i] += 1
    return out, total


def work_out(people: int, items: list[dict], currency: str) -> dict:
    ends = {}
    for end in ("low", "high"):
        whole = [i[end] * i["quantity"] * i["times"] * (people if i["per"] == "person" else 1) for i in items]
        shares, each = add_up([w / people for w in whole])
        ends[end] = {"whole": whole, "shares": shares, "each": each, "all": sum(whole, Decimal(0))}
    low, high = ends["low"], ends["high"]
    if low["all"] < 0:
        raise ValueError("these costs add up to less than nothing: check the signs")
    lines = []
    for n, i in enumerate(items):
        factors = [calc.plain(i[k]) for k in ("quantity", "times") if i[k] != 1]
        price = _span(money(i["low"], currency), money(i["high"], currency))
        worked = " × ".join([price if i["low"] == i["high"] or not factors else f"({price})", *factors])
        if i["per"] == "group":
            whole = _span(money(low["whole"][n], currency), money(high["whole"][n], currency))
            worked = f"{worked} = {whole} for everyone" if factors else f"{whole} for everyone"
        elif factors:
            worked += " each"
        share = _span(money(low["shares"][n], currency), money(high["shares"][n], currency))
        detail = f" ({worked})" if factors or (i["per"] == "group" and people > 1) else ""
        lines.append(f"{i['name']}: {share} per person{detail}{' [assumed]' if i['assumed'] else ''}")
    names = [i["name"].lower() for i in items]
    twice = sorted({i["name"] for i in items if names.count(i["name"].lower()) > 1})
    out = {"people": people, "per_person": _span(money(low["each"], currency), money(high["each"], currency)),
           "total_for_everyone": _span(money(low["all"], currency), money(high["all"], currency)), "lines": lines}
    if assumed := [i["name"] for i in items if i["assumed"]]:
        out["assumed"] = assumed
    if twice:
        out["check"] = f"Listed more than once: {', '.join(twice)}. If it is the same cost, call again with it once."
    return out


async def estimate_costs(app, ctx, args: dict) -> dict:
    try:
        people = _people(args.get("people"))
        listed = args.get("items")
        if not isinstance(listed, list) or not 1 <= len(listed) <= MAX_ITEMS:
            raise ValueError(f"items must be a list of 1 to {MAX_ITEMS} costs, each with name, price and per")
        items = [_item(item, n) for n, item in enumerate(listed, 1)]
        currency = str(args.get("currency") or "").strip()[:5] or "₹"
        out = work_out(people, items, currency)
    except ValueError as e:
        return {"error": str(e)}
    if plan := " ".join(str(args.get("plan") or "").split())[:60]:
        out = {"plan": plan, **out}
    return {**out, "next": NEXT}


# ---------------------------------------------------------------- a sum of costs split by hand

MIN_TERMS, MAX_SHARERS = 3, 500
TURNED_BACK = "use_estimate"


def _tree(expression):
    try:
        return ast.parse(calc.clean(expression), mode="eval").body
    except (SyntaxError, ValueError, TypeError, RecursionError):
        return None


def _terms(node) -> list:
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        return _terms(node.left) + _terms(node.right)
    return [node]


def _listed_costs(node, sharers: int) -> int:
    """How many figures the sum inside `node` adds, when it reads as a list of costs: three or more, and not a plain average (as many
    bare figures as it is divided by). 0 otherwise."""
    if node is None:
        return 0
    for sub in ast.walk(node):
        if isinstance(sub, ast.BinOp) and isinstance(sub.op, (ast.Add, ast.Sub)):
            terms = _terms(sub)
            priced = any(isinstance(t, ast.BinOp) and isinstance(t.op, ast.Mult) for t in terms)
            if len(terms) >= MIN_TERMS and (priced or len(terms) != sharers):
                return len(terms)
    return 0


def _results(turn: list[dict]) -> list[dict]:
    """What calculate returned in this turn."""
    ids = {c["id"] for m in turn for c in (m.get("tool_calls") or []) if c["function"]["name"] == "calculate"}
    out = []
    for m in turn:
        if m["role"] == "tool" and m.get("tool_call_id") in ids:
            try:
                out.append(json.loads(m.get("content") or ""))
            except ValueError:
                continue
    return [r for r in out if isinstance(r, dict)]


def _summed_earlier(done: list[dict], total: Decimal, sharers: int) -> int:
    """The figures in the list of costs that an earlier calculate call of this turn added up to `total`, or 0."""
    for r in reversed(done):
        if r.get("result") == calc.plain(total) and (figures := _listed_costs(_tree(r.get("expression")), sharers)):
            return figures
    return 0


def split_by_hand(messages: list[dict], name: str, args) -> dict | None:
    """Turn back the first calculate call of a turn that divides a hand-written list of costs between a whole number of sharers, either
    in one expression or by dividing a sum worked out a step earlier. That is where a price meant for each person gets added once, or a
    shared price multiplied by the head count. Once a turn only: the same call again runs, for a sum that is something else."""
    if name != "calculate" or not isinstance(args, dict):
        return None
    start = max((i for i, m in enumerate(messages) if context._starts_turn(m)), default=-1)
    turn = messages[start + 1:]
    if any(c["function"]["name"] == "estimate_costs" for m in turn for c in (m.get("tool_calls") or [])):
        return None
    done = _results(turn)
    if any(r.get(TURNED_BACK) for r in done):
        return None
    top = _tree(args.get("expression"))
    if not (isinstance(top, ast.BinOp) and isinstance(top.op, ast.Div) and isinstance(top.right, ast.Constant)):
        return None
    sharers = top.right.value
    if not isinstance(sharers, int) or not 2 <= sharers <= MAX_SHARERS or sharers == 100:      # /100 is a percentage
        return None
    figures = _listed_costs(top.left, sharers)
    if not figures and isinstance(top.left, ast.Constant):
        figures = _summed_earlier(done, Decimal(str(top.left.value)), sharers)
    if not figures:
        return None
    return {"error": f"Not run yet: this divides a hand-written sum of {figures} figures by {sharers}. In such a sum a price each person pays "
                     f"easily gets added once, or a shared price multiplied by {sharers}. If these are costs shared by {sharers} people, call "
                     "estimate_costs with each cost once (per='person' or per='group', with quantity and times) and use its lines. If it is "
                     "something else (an average, a monthly share), send this same calculate call again and it will run.", TURNED_BACK: True}
