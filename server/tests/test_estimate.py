"""A total built from several prices: each price once with who pays it, lines that add up, a hand-written split turned back once, and
the figures a sum used still in sight after the page they came from is cut. All prices here are made up; no model is called."""
import asyncio
import json
import re
from types import SimpleNamespace

from src import agent_loop as al
from src.agent import calc, claim_check, context, estimate
from src.agent.policy import SessionCtx, pre_tool_use
from src.agent.tools import CORE_TOOLS, TOOL_NAMES

# Four friends, four days, two rooms for three nights.
TRIP = [
    {"name": "Flights, return", "price": 18400, "per": "person", "source": "fare page, 10-14 March"},
    {"name": "Ferry out", "price": 900, "per": "person", "source": "ferry page"},
    {"name": "Ferry back", "price": 800, "per": "person", "source": "ferry page"},
    {"name": "Rooms", "price": 2000, "per": "group", "quantity": 2, "times": 3, "source": "hotel page, 10 March"},
    {"name": "Food", "price": 600, "per": "person", "times": 4},
    {"name": "Cab", "price": 3000, "per": "group", "source": "assumption"},
]


def run(**args):
    return asyncio.run(estimate.estimate_costs(None, None, args))


def rupees(line: str) -> int:
    """The per-person figure a line opens with."""
    return int(re.search(r": ₹([\d,]+) per person", line)[1].replace(",", ""))


def user(text):
    return {"role": "user", "content": text}


def used(cid, name, result, **args):
    return [{"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function",
             "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]},
            {"role": "tool", "tool_call_id": cid, "content": result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)}]


def worked(cid, expression):
    return used(cid, "calculate", asyncio.run(calc.calculate(None, None, {"expression": expression})), expression=expression)


# ---------------------------------------------------------------- the tool

def test_each_cost_is_given_once_with_who_pays_it_and_the_lines_add_up():
    out = run(people=4, items=TRIP, plan="base")
    assert out["plan"] == "base" and out["per_person"] == "₹26,250" and out["total_for_everyone"] == "₹1,05,000"
    assert out["lines"] == [
        "Flights, return: ₹18,400 per person",
        "Ferry out: ₹900 per person",
        "Ferry back: ₹800 per person",
        "Rooms: ₹3,000 per person (₹2,000 × 2 × 3 = ₹12,000 for everyone)",
        "Food: ₹2,400 per person (₹600 × 4 each) [assumed]",
        "Cab: ₹750 per person (₹3,000 for everyone) [assumed]",
    ]
    assert sum(map(rupees, out["lines"])) == 26250
    assert out["assumed"] == ["Food", "Cab"] and "check" not in out and "add up" in out["next"]
    assert run(people=4, items=TRIP[:1])["per_person"] == "₹18,400"          # a plan never comes out below one of its own costs


def test_rounding_never_leaves_lines_that_do_not_add_up():
    out = run(people=3, items=[{"name": f"cost {n}", "price": 100, "per": "group"} for n in range(3)])
    assert out["per_person"] == "₹100" and [rupees(line) for line in out["lines"]] == [34, 33, 33]
    out = run(people=7, items=[{"name": "hall", "price": 25000, "per": "group"}, {"name": "snacks", "price": 11111, "per": "group"}])
    assert sum(map(rupees, out["lines"])) == int(out["per_person"].strip("₹").replace(",", "")) == 5159


def test_a_range_stays_a_range_and_prices_may_be_written_as_people_write_them():
    out = run(people=2, items=[{"name": "Room", "price": "₹2,000 + 240", "per": "group", "times": 3},
                               {"name": "Local travel", "price": 400, "up_to": 600, "per": "person", "times": 3}])
    assert out["per_person"] == "₹4,560 to ₹5,160" and out["total_for_everyone"] == "₹9,120 to ₹10,320"
    assert out["lines"][1] == "Local travel: ₹1,200 to ₹1,800 per person ((₹400 to ₹600) × 3 each) [assumed]"
    one = run(people=1, currency="USD", items=[{"name": "Visa", "price": 35.5, "per": "person", "source": "embassy page"}])
    assert one["per_person"] == "USD 36" and one["total_for_everyone"] == "USD 35.50"


def test_a_cost_listed_twice_is_pointed_out():
    out = run(people=4, items=[TRIP[1], {**TRIP[1], "name": "ferry OUT"}])
    assert "Listed more than once" in out["check"]


def test_a_list_that_does_not_say_who_pays_is_refused_with_the_reason():
    good = {"name": "Room", "price": 2000, "per": "group"}
    for args, why in (({"people": 4, "items": [{"name": "Room", "price": 2000}]}, "per='person'"),
                      ({"people": 4, "items": [{**good, "per": "night"}]}, "per='person'"),
                      ({"people": 0, "items": [good]}, "people"), ({"people": 2.5, "items": [good]}, "people"),
                      ({"items": [good]}, "people is missing"), ({"people": 4, "items": []}, "items must be"),
                      ({"people": 4, "items": "room 2000"}, "items must be"), ({"people": 4, "items": ["room"]}, "must be an object"),
                      ({"people": 4, "items": [{**good, "name": " "}]}, "no name"),
                      ({"people": 4, "items": [{**good, "price": "about two thousand"}]}, "price"),
                      ({"people": 4, "items": [{**good, "price": True}]}, "price is missing"),
                      ({"people": 4, "items": [{**good, "price": "10000000000000"}]}, "too large"),
                      ({"people": 4, "items": [{**good, "up_to": 1000}]}, "up_to"),
                      ({"people": 4, "items": [{**good, "quantity": 0}]}, "quantity"),
                      ({"people": 4, "items": [{**good, "price": -5}]}, "less than nothing")):
        out = run(**args)
        assert why in out["error"] and "per_person" not in out, (args, out)


def test_the_tool_is_declared_allowed_and_wired():
    assert "estimate_costs" in TOOL_NAMES and "estimate_costs" in {t["function"]["name"] for t in CORE_TOOLS}
    assert pre_tool_use(SessionCtx("s", "t", "TRUSTED"), "estimate_costs", {}, TOOL_NAMES).verdict == "allow"
    assert pre_tool_use(SessionCtx("s", "t", "UNTRUSTED", party_id="p"), "estimate_costs", {}, TOOL_NAMES).verdict == "deny"
    assert al.EXECUTORS["estimate_costs"] is estimate.estimate_costs


def test_the_claim_check_sees_the_figures_the_estimate_gave():
    many = [*TRIP, *({"name": f"Entry ticket {n}", "price": 50 + n, "per": "person"} for n in range(20))]
    msgs = [user("per person kharcha?"), *used("e", "estimate_costs", run(people=4, items=many), people=4, items=many)]
    (receipt,) = claim_check.evidence(msgs, "Per person ₹99,999.")["receipts_this_turn"]
    assert '"per_person": "₹' in receipt["result"] and '"total_for_everyone"' in receipt["result"]


# ---------------------------------------------------------------- a sum of costs split by hand

# Per-person prices added once and group prices already multiplied out, then all of it divided by the head count.
MIXED = "18400 + 900 + 800 + 2000*6 + 600*4 + 500*4"


def split(messages, expression):
    return estimate.split_by_hand(messages, "calculate", {"expression": expression})


def test_dividing_a_hand_written_list_of_costs_is_turned_back_once():
    msgs = [user("per person total kitna?"), *worked("c1", MIXED)]
    assert split([user("per person total kitna?")], MIXED) is None              # adding it is fine; splitting it is the risk
    back = split(msgs, "36,500/4")
    assert back["use_estimate"] and "6 figures by 4" in back["error"] and "estimate_costs" in back["error"]
    again = [*msgs, *used("c2", "calculate", back, expression="36500/4")]
    assert split(again, "36500/4") is None                                       # the same call again runs
    for one_step in (f"({MIXED})/4", "(18400+900+800+12000+2400)/4", "(18400+900+800)*(1+5%)/4", "(2000*6 + 600*4 + 3000)/3"):
        assert split([user("split it")], one_step), one_step
    decimals = [user("split"), *worked("c1", "100.50 + 200.25 + 300 + 7*2")]
    assert split(decimals, "614.75/5")


def test_other_arithmetic_is_left_alone():
    start = [user("hisaab")]
    for fine in ("(4200+3900+4500)/3",                       # a plain average
                 "84500*(1-2.5%)*(1+5%)", "11800/1.18", "(100+200+300)/100", "240000*14%*8/12", "(1200+300)/4", "2000*6/4",
                 "(18400+900+800)/1", "5 +", "", None):
        assert split(start, fine) is None, fine
    assert split([*start, *worked("c1", "4200+3900+4500")], "12600/3") is None       # the same average in two steps
    assert split([*start, *worked("c1", MIXED)], "9999/4") is None                   # dividing some other figure
    earlier = [user("pehla sawaal"), *worked("c1", MIXED), {"role": "assistant", "content": "Rs 36,500"}, user("isko 4 mein baanto")]
    assert split(earlier, "36500/4") is None                                         # a total from an earlier turn
    listed = [*start, *used("e", "estimate_costs", run(people=4, items=TRIP), people=4, items=TRIP)]
    assert split(listed, f"({MIXED})/4") is None                                     # already worked out properly
    assert estimate.split_by_hand(start, "run_python", {"expression": f"({MIXED})/4"}) is None


def test_in_the_loop_the_wrong_per_person_figure_is_never_computed(monkeypatch):
    async def tenant(pool, tenant_id):
        return SimpleNamespace(id=tenant_id)
    monkeypatch.setattr(al.tenants, "by_id", tenant)
    app = SimpleNamespace(state=SimpleNamespace(pool=None))
    messages = [user("5 din ka per person kharcha?")]
    row = {"id": "s1", "tenant_id": "t1", "trust": "TRUSTED", "party_id": None, "files": [], "grants": [], "messages": messages}

    def step(cid, name, **args):
        call = {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
        messages.append({"role": "assistant", "content": "", "tool_calls": [call]})
        assert asyncio.run(al._process(app, row, messages, [call])) is False
        return json.loads(messages[-1]["content"])

    assert step("1", "calculate", expression=MIXED)["result"] == "36500"
    back = step("2", "calculate", expression="36500/4")
    assert back["use_estimate"] and "result" not in back
    assert step("3", "estimate_costs", people=4, items=TRIP)["per_person"] == "₹26,250"


# ---------------------------------------------------------------- the figures a sum used survive the cut

def page(url, title, *rows, filler=120):
    """A browser result as the loop stores it: controls first, one per line, the interesting rows far down."""
    lines = [f'[{n}] link "a menu item with a long name"' for n in range(filler)]
    return json.dumps({"url": url, "title": title, "page": "\n".join(["top bar:", *lines, *rows, *lines])}, ensure_ascii=False)


FARES = page("https://flights.example/a-b", "A to B flights from ₹11,111", '[500] clickable "10 March"', '[501] text "₹19,400"',
             '[502] clickable "14 March ₹18,250"')


def later(n, start=0):
    return [m for i in range(start, start + n) for m in used(f"w{i}", "web_search", {"results": ["x" * 80]}, query=f"q{i}")]


def history(*sums):
    return [{"role": "system", "content": "s"}, user("trip ka kharcha"), *used("p", "browser_step", FARES, action="navigate"),
            *sums, *later(8)]


def page_of(messages):
    return next(m["content"] for m in messages if m.get("tool_call_id") == "p")


def test_a_cut_page_keeps_the_lines_whose_figures_a_sum_used():
    assert "19,400" not in page_of(context.compact(history()))                   # nothing used: cut to its head, as before
    out = context.compact(history(*worked("c", "19400 + 18250")))
    cut = page_of(out)
    assert "from ₹11,111" in cut and "...[truncated " in cut and len(cut) < 600 + 100 + context.KEPT_CHARS
    assert '"10 March" / [501] text "₹19,400"' in cut.replace("\\", "") and "14 March ₹18,250" in cut
    assert context.compact(out) == out                                           # cutting again changes nothing


def test_the_prices_listed_for_an_estimate_are_kept_too():
    items = [{"name": "Flights", "price": 19400, "up_to": "18,250", "per": "person"}]
    cut = page_of(context.compact(history(*used("e", "estimate_costs", {"per_person": "₹19,400"}, people=1, items=items))))
    assert "19,400" in cut and "18,250" in cut


def test_the_kept_lines_survive_each_later_cut():
    pages = [m for i in range(2) for m in used(f"q{i}", "browser_step", page(f"https://x.example/{i}", "other"), action="navigate")]
    msgs = [{"role": "system", "content": "s"}, user("trip"), *used("p", "browser_step", FARES, action="navigate"),
            *worked("c", "19400+18250"), *pages]
    first = context.compact(msgs)                                                # an earlier page among recent steps: 1,500
    assert 1400 < len(page_of(first)) < 2500 and "19,400" in page_of(first)
    again = context.compact([*first, *later(8)])                                 # now old: 600
    assert len(page_of(again)) < 600 + 100 + context.KEPT_CHARS and "19,400" in page_of(again) and "18,250" in page_of(again)
    tight = context.compact(again, budget_chars=2_000)
    assert "19,400" in page_of(tight) and context.compact(tight, budget_chars=2_000) == tight


def test_a_figure_lying_on_the_cut_itself_is_kept_whole():
    text = "x" * 596 + "19,400 rupees " + "y" * 3000
    cut = context._clip(text, 600, frozenset({"19400"}))
    assert "19,400 rupees" in cut.split(context.KEPT)[1]


def test_a_control_number_is_not_taken_for_a_price_and_long_figures_come_first():
    refs = page("https://x.example", "t", filler=700)                             # controls numbered [0] to [699], twice
    assert context.KEPT not in context._clip(refs, 600, frozenset({"500", "298"}))
    noisy = "x" * 700 + "".join(f"\n{'room ' * 12}{n} per night" for n in range(101, 130)) + "\nfare ₹19,400"
    kept = context._clip(noisy, 600, frozenset({"19400", *map(str, range(101, 130))})).split(context.KEPT)[1]
    assert "19,400" in kept.split(" | ")[0] and 500 < len(kept) <= context.KEPT_CHARS      # 30 figures, room for only some


def test_only_figures_written_into_sums_count():
    msgs = [*worked("c", "2240*4 + 18,250 + 5% + 7.50"), *used("w", "web_search", {}, query="flight 99999"),
            {"role": "assistant", "content": "", "tool_calls": [{"id": "z", "type": "function",
             "function": {"name": "calculate", "arguments": "{not json"}}]}]
    assert context.used_figures(msgs) == {"2240", "18250"}
