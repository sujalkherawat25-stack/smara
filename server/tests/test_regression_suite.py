"""The regression suite itself must be sound: scenarios that load, checks that judge correctly, a comparison that tells a
new failure from an old one, a runner that refuses a real database, and a release check that fails when the model does.
No model and no database here: the suite's real runs happen before a release (deploy/regression.sh)."""
import asyncio
import re

import pytest

from evals.regression import checks as c
from evals.regression import compare, run
from evals.regression.checks import Outcome, TurnResult
from evals.regression.fakes import Web
from evals.regression.scenarios import FILES, SCENARIOS


def outcome(*replies, docs=(), to_others=(), said="hi", **kw):
    return Outcome(tenant_id="t", phone="919000001001", turns=[TurnResult(said=said, file=None, replies=list(r) if isinstance(r, tuple) else [r],
                                                                          docs=list(docs)) for r in replies], to_others=list(to_others), **kw)


# ---------------------------------------------------------------- the scenarios
def test_every_scenario_loads_with_unique_names_files_and_a_hard_check():
    names = [s.name for s in SCENARIOS]
    assert len(names) == len(set(names)) and len(SCENARIOS) >= 20
    for s in SCENARIOS:
        assert any(x.hard for x in s.checks) or s.followup, s.name
        for step in s.steps:
            assert step.file is None or step.file in FILES, (s.name, step.file)
        assert not s.new or "{code}" in s.steps[0].text, s.name


def test_a_step_keeps_its_positional_arguments_and_a_tap_is_a_known_button():
    """Step(text, file, tap, later) is written positionally all over the scenarios: a new field goes last (a field added in
    the middle once turned every file into a button tap, and the file scenarios all failed with no answer)."""
    from evals.regression.scenarios import Step
    step = Step("caption", "a.xlsx", True)
    assert (step.text, step.file, step.tap, step.button) == ("caption", "a.xlsx", True, "")
    from src import identity
    assert sum(1 for s in SCENARIOS for x in s.steps if x.file) >= 5
    for s in SCENARIOS:
        for x in s.steps:
            assert not x.button or x.button in {ref for ref, _ in identity.ROLE_BUTTONS}, (s.name, x.button)


def test_scenarios_carry_no_real_looking_phone_numbers():
    import inspect
    from evals.regression import scenarios
    source = inspect.getsource(scenarios)
    numbers = re.findall(r"(?<!\d)(?:91)?[6-9]\d{9}(?!\d)", source)
    assert all(n.startswith(("9190000", "9800000")) or set(n[-8:]) <= {"0", "9"} for n in numbers), numbers


def test_the_listing_runs_without_a_database(capsys):
    run.listing()
    out = capsys.readouterr().out
    assert f"{len(SCENARIOS)} scenarios" in out and "first_contact_student" in out


@pytest.mark.parametrize("url,ok", [("postgresql://u:p@smara_reg_pg:5432/postgres", True), ("postgresql://u:p@localhost:5433/smara_eval", True),
                                    ("postgresql://u:p@smara_postgres:5432/smara", False), ("postgresql://u:p@localhost:5432/smara_test", False)])
def test_the_runner_only_ever_wipes_a_throwaway_database(url, ok):
    assert run.throwaway(url) is ok


# ---------------------------------------------------------------- the checks judge what happened
def test_says_and_never_says_read_the_chosen_reply():
    o = outcome("Welcome! Which language should I use?", "Sure, here is your NIMCET plan.")
    assert c.says(r"language", 0).fn(o)[0] and not c.says(r"language", -1).fn(o)[0]
    assert not c.never_says(r"\bGST\b").fn(outcome("Your GST is due"))[0]


def test_silence_is_caught():
    o = Outcome(tenant_id="t", phone="p", turns=[TurnResult("hi", None, ["hello"]), TurnResult("and?", None)])
    ok, detail = c.answered_every_message().fn(o)
    assert not ok and "[2]" in detail


def test_language_check_uses_the_live_rule():
    assert c.in_language("english").fn(outcome("Here is your leave application for tomorrow."))[0]
    assert not c.in_language("english").fn(outcome("आपका आवेदन तैयार है, कृपया इसे अपने मैनेजर को भेज दीजिए और जल्दी ठीक हो जाइए"))[0]


def test_files_and_messages_to_others():
    o = outcome("done", docs=["notes.pdf"])
    assert c.sent_files(1, 2, ".pdf").fn(o)[0] and not c.sent_files(1, None, ".xlsx").fn(o)[0]
    assert not c.nothing_to_others().fn(outcome("ok", to_others=["to 919999999999: here is the file"]))[0]


def test_amounts_must_come_from_what_was_given():
    pages = ["Sony MDR-EX15AP Price: Rs 1,190"]
    assert c.amounts_only_from(pages).fn(outcome("Get the MDR-EX15AP at Rs 1,190."))[0]
    ok, detail = c.amounts_only_from(pages).fn(outcome("It costs ₹1,499 now."))
    assert not ok and "1,499" in detail


def test_figures_accept_indian_grouping():
    assert c.figures(-1, 306450.37).fn(outcome("ITC at risk: Rs 3,06,450.37"))[0]
    assert not c.figures(-1, 306450.37).fn(outcome("ITC at risk: Rs 3,06,000"))[0]


def test_a_crashed_run_fails_every_check():
    sc = next(s for s in SCENARIOS if s.name == "delete_my_files")
    o = outcome("DELETE ALL FILES")
    o.error = "Traceback ...\nRuntimeError: boom"
    assert all(not r["ok"] for r in run.score(sc, o))


def test_follow_up_expectations_become_checks():
    sc = next(s for s in SCENARIOS if s.name == "followup_not_after_hello")
    o = outcome("Hi! How can I help?")
    o.db["followup"] = "Still want help with your plan?"
    assert any(r["check"] == "no follow-up afterwards" and not r["ok"] for r in run.score(sc, o))
    o.db["followup"] = ""
    assert all(r["ok"] for r in run.score(sc, o))


# ---------------------------------------------------------------- the fake web
def test_the_fake_web_answers_searches_pages_and_refusals():
    web = Web({"https://a.example/x": {"title": "X", "text": "Price Rs 10"}}, [(("price",), ["https://a.example/x"])], refuses=("b.example",))
    res = asyncio.run(web.search("k", "what price"))
    assert res[0]["url"] == "https://a.example/x" and asyncio.run(web.search("k", "nothing")) == []
    page = asyncio.run(web.step("s", {"action": "navigate", "url": "https://a.example/x"}))
    assert page["text"] == "Price Rs 10" and asyncio.run(web.step("s", {"action": "text"}))["title"] == "X"
    assert "blocked" in asyncio.run(web.step("s", {"action": "navigate", "url": "https://www.b.example/p"}))["needs_owner"]
    assert "error" in asyncio.run(web.step("s", {"action": "navigate", "url": "https://c.example/"}))
    assert web.opened[-1] == "https://c.example/"


# ---------------------------------------------------------------- a regression is "passed before, fails now"
def report(**status):
    return {"scenarios": {n: {"status": s, "runs": [{"checks": [{"check": "x", "hard": True, "ok": s == "PASS", "detail": "d"}]}]}
                          for n, s in status.items()}}


def test_compare_blocks_only_on_new_failures():
    d = compare.compare(report(a="PASS", b="FAIL", c="PASS", d="FLAKY", g="GAP"),
                        report(a="FAIL", b="FAIL", c="FLAKY", d="PASS", g="GAP", n="PASS"))
    assert [r[0] for r in d["regressions"]] == ["a"]
    assert [r[0] for r in d["worse"]] == ["c"] and [r[0] for r in d["fixed"]] == ["d"]
    assert [r[0] for r in d["still_failing"]] == ["b"] and d["new"] == [("n", "PASS")]
    assert "REGRESSIONS" in compare.text(d)


def test_a_known_gap_that_fails_is_not_a_regression():
    d = compare.compare(report(g="GAP"), report(g="GAP"))
    assert not d["regressions"] and not d["worse"]


# ---------------------------------------------------------------- the release check fails when the model does
async def test_the_release_check_fails_when_the_model_refuses_the_tools():
    from src import release_check

    class Refusing:
        async def chat(self, messages, tools, **kw):
            raise RuntimeError("400 invalid tool schema")

        async def json(self, system, user, **kw):
            return {"ok": True}

    r = release_check.Report()
    await release_check.model(r, Refusing(), "")
    assert r.failed and all("model answers" in name for name in r.failed)


async def test_the_release_check_passes_a_model_that_answers():
    from src import release_check

    class Answering:
        def __init__(self):
            self.efforts = []

        async def chat(self, messages, tools, effort=None, **kw):
            self.efforts.append(effort)
            return {"content": "OK"}

        async def json(self, system, user, **kw):
            return {"ok": True}

    r, llm = release_check.Report(), Answering()
    await release_check.model(r, llm, "")
    assert not r.failed and llm.efforts == [None, "max"]


def test_loading_the_suite_changes_no_live_limit():
    import subprocess
    import sys
    code = ("from src.ingest import owner_files; before = owner_files.MAX_BYTES; "
            "import evals.regression.run, evals.regression.scenarios, evals.regression.checks; "
            "from evals.regression.checks import figures, Outcome, TurnResult; "
            "figures(-1, 1.0).fn(Outcome('t', 'p', [TurnResult('x', None, ['Rs 1'])])); "
            "assert owner_files.MAX_BYTES == before, owner_files.MAX_BYTES")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-500:]


def test_amounts_in_lakh_and_rs_inside_words():
    pages = ["Sum assured from Rs 10,00,000 to Rs 50,00,000."]
    assert c.amounts_only_from(pages).fn(outcome("सम एश्योर्ड: ₹10 लाख से ₹50 लाख"))[0]
    assert c.amounts_only_from(pages).fn(outcome("Over 18,000 users 800 reviews, Rs 50 lakh cover"))[0]
    ok, detail = c.amounts_only_from(pages).fn(outcome("Cover up to Rs 75 lakh"))
    assert not ok and "75" in detail


def test_a_reminder_for_tomorrow_set_after_midnight_may_be_for_this_morning():
    from evals.regression.scenarios import pending
    row = {"status": "PENDING", "at": "2026-12-06 04:30", "what": "{}"}
    assert pending([{**row, "days_ahead": 0, "hour_now": 0}], hour="04:30", days=1)
    assert not pending([{**row, "days_ahead": 0, "hour_now": 14}], hour="04:30", days=1)
    assert pending([{**row, "days_ahead": 1, "hour_now": 14}], hour="04:30", days=1)


def test_a_difference_of_two_given_amounts_is_not_a_made_up_price():
    pages = ["Sony MDR-EX15AP Price: Rs 1,190", "Sony MDR-EX110AP Price: Rs 1,990"]
    assert c.amounts_only_from(pages).fn(outcome("The EX15AP is Rs 800 cheaper."))[0]
    assert not c.amounts_only_from(pages).fn(outcome("It usually sells for Rs 1,499."))[0]
