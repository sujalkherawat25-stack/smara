"""The web helper behind `browse` (src/agent/browse.py): one job on public sites in its own short conversation, so a page lookup
no longer re-sends the whole chat, the tool list and every earlier page on every click. Offline: a fake model and a fake browser."""
import json

import pytest

from src import agent_loop as al
from src.agent import browse, tools
from src.agent.policy import SessionCtx


def call(name, cid="c1", **args):
    return {"content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}],
            "_usage": {"model": "m", "prompt": 3000, "completion": 100, "total": 3100}}


def say(text):
    return {"content": text, "_usage": {"model": "m", "prompt": 3000, "completion": 200, "total": 3200}}


class LLM:
    def __init__(self, *script):
        self.script, self.seen = list(script), []

    async def chat(self, messages, tools_, **kw):
        self.seen.append((json.loads(json.dumps(messages)), [t["function"]["name"] for t in tools_]))
        return dict(self.script.pop(0)) if self.script else say("(nothing more)")


BIG_PAGE = "\n".join(f'  [{i}] link "Related item {i}"' for i in range(1, 400))


class Browsers:
    """A site that refuses the browser, a travel site with a search form, and a page with a Send button."""
    def __init__(self):
        self.url, self.steps = "", []

    def page(self, sid):
        return {"url": self.url, "page": self.controls()}

    def controls(self):
        if "fly.example" in self.url:
            return '[5] combobox "From"\n[6] combobox "To"\n[9] button "Search"\n[12] textbox "Message to the airline"\n[13] button "Send"'
        return ""

    async def step(self, sid, a, tenant_id=None, **kw):
        self.steps.append(a)
        if a["action"] == "navigate":
            if "refuses.example" in a["url"]:
                return {"error": "the site refused this browser (net::ERR_HTTP2_PROTOCOL_ERROR).", "refused": True,
                        "url": "chrome-error://chromewebdata/"}
            self.url = a["url"]
            return {"url": self.url, "title": "Fly", "page": self.controls() + "\n" + BIG_PAGE, "text": "Book flights " * 3000,
                    "browser": "cloud"}
        if a["action"] == "click" and a.get("ref") == 9:
            self.url = "https://fly.example/results"
            return {"url": self.url, "title": "Results", "page": "", "text": "6E 2405 08:40 Rs 7,399"}
        return {"url": self.url, "title": "Fly", "changes": "value typed", "page": self.controls()}


class App:
    def __init__(self, llm):
        self.state = type("S", (), {})()
        self.state.llm, self.state.browsers, self.state.pool = llm, Browsers(), None


ROW = {"id": "00000000-0000-0000-0000-0000000000aa", "tenant_id": "00000000-0000-0000-0000-0000000000bb", "trust": "TRUSTED",
       "party_id": None, "files": [], "messages": [], "grants": []}
used = []


async def record(pool, row, usage):
    used.append(usage.get("total", 0))


def acted(app):
    """The steps the helper asked for (not its own waits for a page to finish loading)."""
    return [a["action"] for a in app.state.browsers.steps if a["action"] not in ("wait", "read")]


def job(app, goal="AMD to HYD fares on 8 Dec"):
    return browse.run(app, ROW, {"goal": goal}, lambda: al._ctx(ROW, "c1", app.state.browsers), record, tools.TOOL_NAMES)


async def test_a_whole_form_in_one_step_and_a_short_context_each_step():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://fly.example/"}]),
              call("act", cid="c2", actions=[{"action": "fill", "ref": 5, "value": "Ahmedabad"}, {"action": "fill", "ref": 6, "value": "Hyderabad"},
                                             {"action": "click", "ref": 9}, {"action": "text"}]),
              say("6E 2405 08:40 Rs 7,399 (https://fly.example/results)\nNot found: return fares"))
    app = App(llm)
    out = await job(app)
    assert acted(app) == ["navigate", "fill", "fill", "click", "text"]   # reading the new results page needs no refs
    assert "7,399" in out["found"] and out["model_calls"] == 3 and out["pages_read"][-1] == "https://fly.example/results"
    for messages, offered in llm.seen:
        assert offered == ["search", "act"] and len(json.dumps(messages)) < 16_000                # never the whole chat or page (PAGE_CHARS + escaping)
    assert "Steps so far" in llm.seen[2][0][1]["content"] and "fill [5] = 'Ahmedabad'" in llm.seen[2][0][1]["content"]


async def test_a_site_that_refused_is_not_tried_again_in_the_same_job():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://www.refuses.example/"}]),
              call("act", cid="c2", actions=[{"action": "navigate", "url": "https://refuses.example/flights"}]),
              say("Not found: fares. Sites that refused: refuses.example"))
    app = App(llm)
    out = await job(app)
    assert len(acted(app)) == 1 and out["refused_sites"] == ["refuses.example"]
    assert "already refused" in llm.seen[2][0][-1]["content"]


async def test_the_job_stops_at_its_ceiling_and_reports_what_it_has():
    llm = LLM(*[call("act", cid=f"c{i}", actions=[{"action": "scroll", "ref": i}]) for i in range(browse.MAX_CALLS)],
              say("Found so far: nothing useful"))
    app = App(llm)
    app.state.browsers.url = "https://fly.example/"
    out = await job(app)
    assert out["unfinished"] and out["model_calls"] == browse.MAX_CALLS + 1 and out["found"] == "Found so far: nothing useful"


async def test_sending_what_was_typed_is_left_for_the_owners_tap_and_the_main_chat_knows_what_was_typed():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://fly.example/"}]),
              call("act", cid="c2", actions=[{"action": "fill", "ref": 12, "value": "Please refund my ticket"},
                                             {"action": "press", "value": "Enter"}]),
              say("Typed the message; sending needs the owner."))
    app = App(llm)
    out = await job(app, "ask the airline for a refund")
    assert acted(app) == ["navigate", "fill"]          # Enter was not pressed
    assert out["stopped"] and "press" in out["step_not_done"]
    content = tools.bounded(out)
    assert content.startswith('{"typed_into": ')
    msgs = [{"role": "assistant", "content": "", "tool_calls": [{"id": "b1", "function": {"name": "browse", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "b1", "content": content}]
    assert al.last_fill(msgs) == ("12", "Please refund my ticket")                         # the main chat's checks see it
    assert al.fill_place(msgs)[0] == 'textbox "Message to the airline"'


def test_a_browse_that_typed_nothing_clears_an_older_fill():
    msgs = [{"role": "assistant", "content": "", "tool_calls": [{"id": "f", "function": {"name": "browser_step",
             "arguments": json.dumps({"action": "fill", "ref": 3, "value": "hi"})}}]},
            {"role": "tool", "tool_call_id": "f", "content": "{}"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "b", "function": {"name": "browse", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "b", "content": json.dumps({"found": "x"})}]
    assert al.last_fill(msgs) == ("", "")


@pytest.mark.parametrize("trust", ["UNTRUSTED"])
def test_only_the_owners_own_conversations_may_browse(trust):
    from src.agent.policy import pre_tool_use
    ctx = SessionCtx("s", "t", trust)
    assert pre_tool_use(ctx, "browse", {"goal": "x"}, tools.TOOL_NAMES).verdict == "deny"
    assert pre_tool_use(SessionCtx("s", "t", "TRUSTED"), "browse", {"goal": "x"}, tools.TOOL_NAMES).verdict == "allow"


async def test_the_same_steps_a_third_time_are_turned_back_without_touching_the_browser():
    same = [{"action": "scroll", "value": "down"}]
    llm = LLM(*[call("act", cid=f"c{i}", actions=same) for i in range(3)], say("Not found: anything"))
    app = App(llm)
    app.state.browsers.url = "https://fly.example/"
    await job(app)
    assert len(acted(app)) == 2 and "tried these same controls twice" in llm.seen[3][0][-1]["content"]


def test_actions_sent_as_text_are_still_read():
    one = {"action": "navigate", "url": "https://x.example/"}
    assert browse.steps_of([one]) == [one]
    assert browse.steps_of(json.dumps([one])) == [one]
    assert browse.steps_of(['[{"action": "navigate"', '"url": "https://x.example/"}]']) == [one]
    assert browse.steps_of("nonsense") == []


async def test_after_three_turned_back_repeats_the_job_ends_with_what_it_has():
    same = [{"action": "click", "ref": 5}, {"action": "wait", "value": "1000"}]
    llm = LLM(*[call("act", cid=f"c{i}", actions=same + [{"action": "wait", "value": str(i)}]) for i in range(8)],
              say("Found so far: nothing"))
    app = App(llm)
    app.state.browsers.url = "https://fly.example/"
    out = await job(app)
    assert out["unfinished"] and out["model_calls"] == 6 and acted(app) == ["click", "click"]


async def test_a_browser_that_breaks_ends_the_step_not_the_chat():
    """25 Dec 2026: one TypeError inside the helper failed six reminder runs in a row; a broken step is now an error the job can act on."""
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://fly.example/"}]), say("Not found: fares. The browser failed."))
    app = App(llm)

    async def broken(*_a, **_k):
        raise TypeError("step() got an unexpected keyword argument")
    app.state.browsers.step = broken
    out = await job(app)
    assert out["found"].startswith("Not found") and "the browser failed on this step (TypeError)" in llm.seen[1][0][-1]["content"]
