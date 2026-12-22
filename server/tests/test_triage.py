"""The quick look at each owner message (src/agent/triage.py) and what it decides: how hard to think, and whether the law rules join
the instructions. The browser guide comes with the first page of a turn. Offline: a fake model, no database."""
import asyncio
import json

import pytest

from src import agent_loop as al
from src.agent import prompt, triage


def owner(text):
    return {"role": "user", "content": text}


def smara(text):
    return {"role": "assistant", "content": text}


def called(name, cid):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": name, "arguments": "{}"}}]}


SYSTEM = {"role": "system", "content": "you are Smara"}


class Quick:
    def __init__(self, answer=None, fail=None, slow=False):
        self.answer, self.fail, self.slow, self.calls = answer, fail, slow, []

    async def json(self, system, user, **kw):
        self.calls.append(json.loads(user))
        if self.slow:
            await asyncio.sleep(60)
        if self.fail:
            raise self.fail
        return self.answer


@pytest.fixture(autouse=True)
def fresh():
    triage._SEEN.clear()
    token = triage.CURRENT.set(None)
    yield
    triage.CURRENT.reset(token)


def test_the_look_reads_the_latest_message_and_the_lines_before_it_not_system_notes():
    msgs = [SYSTEM, owner("Is share application money a liability?"), smara("It is shown as a current liability..."),
            owner("[system note] Before this goes out: ..."), owner("yes, combine them in English")]
    asked = triage.what_to_read(msgs)
    assert asked["latest_message"] == "yes, combine them in English"
    assert asked["chat_before"] == ["Person: Is share application money a liability?", "Smara: It is shown as a current liability..."]
    assert triage.what_to_read([SYSTEM]) is None


async def test_one_look_per_message_however_often_the_run_resumes():
    quick = Quick({"law": True, "parts": False})
    msgs = [SYSTEM, owner("loan to a director: 185 or 186?")]
    assert await triage.look(quick, "s1", msgs) == {"law": True, "parts": False, "books": True, "smara": True}
    assert await triage.look(quick, "s1", msgs + [called("law_lookup", "c1")]) == {"law": True, "parts": False, "books": True, "smara": True}
    assert len(quick.calls) == 1
    assert await triage.look(quick, "s1", msgs + [smara("..."), owner("thanks")]) is not None and len(quick.calls) == 2


@pytest.mark.parametrize("quick", [Quick(fail=RuntimeError("down")), Quick({"law": "yes"}), Quick("not json")])
async def test_a_look_that_fails_leaves_it_to_the_word_lists(quick):
    before = triage.stats()["failed"]
    assert await triage.look(quick, "s2", [SYSTEM, owner("section 186?")]) is None
    assert triage.stats()["failed"] == before + 1


async def test_a_slow_look_never_holds_up_the_answer(monkeypatch):
    monkeypatch.setattr(triage, "TIMEOUT_S", 0.05)
    assert await triage.look(Quick(slow=True), "s3", [SYSTEM, owner("hi")]) is None


def test_a_law_lookup_earlier_in_the_chat_no_longer_keeps_every_turn_at_max():
    legal = [SYSTEM, owner("loan to director?"), called("law_lookup", "c1"), {"role": "tool", "tool_call_id": "c1", "content": "{}"},
             smara("Section 185 applies."), owner("And this is the GSTR-2B [file_ref=local:a:2b.xlsx]")]
    assert al.careful(legal)                                  # the word lists: a law lookup in the last 30 messages
    triage.CURRENT.set({"law": False, "parts": False})        # the look: this message is a report on their file
    assert not al.careful(legal) and al.effort_for(legal) is None
    legal += [called("law_lookup", "c2")]                     # a lookup Smara makes in this turn still thinks carefully
    assert al.careful(legal) and al.effort_for(legal) == "max"


def test_the_look_decides_law_and_parts_for_the_effort():
    triage.CURRENT.set({"law": True, "parts": False})
    assert al.effort_for([SYSTEM, owner("yes")]) == "max"
    triage.CURRENT.set({"law": False, "parts": True})
    assert al.effort_for([SYSTEM, owner("plan my week")]) == "medium"
    triage.CURRENT.set({"law": False, "parts": False})
    assert al.effort_for([SYSTEM, owner("What is in section 3 of my CV? And 2? And 4?")]) is None


def test_law_and_browser_rules_are_packs_not_in_every_turn():
    assert "Income-tax Act, 2025" in prompt.LAW and "Income-tax Act, 2025" not in prompt.BASE
    assert "Cash or a bank balance is always an asset" in prompt.LAW and "Cash or a bank balance" not in prompt.BASE
    assert "Act ONLY by a ref" in prompt.BROWSING and "Act ONLY by a ref" not in prompt.BASE
    assert "185" not in prompt.BASE and "law_lookup" in prompt.BASE


def test_the_browser_guide_comes_once_a_turn_with_the_first_page():
    msgs = [SYSTEM, owner("find a 1 TB SSD under 6000"), called("browser_step", "b1")]
    assert not al.guide_given(msgs)
    msgs.append({"role": "tool", "tool_call_id": "b1", "content": json.dumps({al.GUIDE_KEY: prompt.BROWSING, "url": "x"})})
    assert al.guide_given(msgs)
    assert not al.guide_given(msgs + [smara("Found 3."), owner("open the second one")])


def test_ledger_and_report_tools_come_only_when_the_turn_may_need_them():
    from src.agent import tools
    plan = [SYSTEM, owner("Make me a 4-week NIMCET revision plan")]
    assert al.tools_for(plan) is tools.TOOLS                       # no look: everything, as before
    triage.CURRENT.set({"law": False, "parts": False, "books": False})
    offered = {t["function"]["name"] for t in al.tools_for(plan)}
    assert not offered & tools.ACCOUNTS_TOOLS and {"run_python", "browser_step", "schedule_followup", "ask_owner"} <= offered
    books = [{"role": "system", "content": "you are Smara" + prompt.BOOKS}, owner("hi")]
    assert al.tools_for(books) is tools.TOOLS                      # a ledger or book words: the books rules and their tools
    attached = [SYSTEM, owner("[The owner attached a file: file_ref=local:a:2b.xlsx]")]
    assert al.tools_for(attached) is tools.TOOLS
    used = [SYSTEM, owner("same as before"), called("gst_reconcile", "g1")]
    assert al.tools_for(used) is tools.TOOLS


def test_with_a_look_the_book_words_no_longer_decide_the_books_rules():
    flight = "My flight is tomorrow. Remind me at 4:30 am to leave for the airport."
    assert prompt.keeps_books("No ledger yet.", "TRUSTED", flight)       # the word list alone: 'remind' is a book word
    assert not prompt.keeps_books("No ledger yet.", "TRUSTED", None)     # build_system with a look passes no query to it
    assert prompt.keeps_books("Ledger: 10 invoices", "TRUSTED", None)    # an owner who keeps books here always gets the rules


async def test_books_is_assumed_when_the_look_does_not_say():
    assert (await triage.look(Quick({"law": False}), "s9", [SYSTEM, owner("hi")]))["books"] is True
    assert (await triage.look(Quick({"law": False, "books": False}), "s10", [SYSTEM, owner("hi")]))["books"] is False
