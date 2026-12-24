"""The web helper keeps what it reads. Found on a job search (5 Dec 2026): it read a list of jobs, went to the next list, and the
first list was gone (only the latest page is shown, earlier ones are one-line steps), so it went back, and back again, until its
own repeat rule stopped it, and the report then blamed the site. Also: a job page with 250 links left no room for its own words,
and "open it, then read it" in one step never read it. Fakes only: no model, no real sites."""
import json

from src import agent_loop as al
from src.agent import browse, tools


def call(name, cid="c1", **args):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": cid, "function": {"name": name, "arguments": json.dumps(args)}}]}


def say(text):
    return {"role": "assistant", "content": text}


class LLM:
    def __init__(self, *script):
        self.script, self.seen = list(script), []

    async def chat(self, messages, tools_, **kw):
        self.seen.append(json.loads(json.dumps(messages)))
        return dict(self.script.pop(0)) if self.script else say("(nothing more)")


class Browsers:
    def __init__(self):
        self.url, self.steps = "", []

    def page(self, sid):
        return {"url": self.url}

    async def step(self, sid, a, tenant_id=None, **kw):
        self.steps.append(a)
        if a["action"] == "navigate":
            self.url = a["url"]
            return {"url": self.url, "title": "Jobs", "page": "\n".join(f'[{i}] link "Job {i}"' for i in range(300)),
                    "text": "Header " * 400}
        if a["action"] == "text":
            return {"url": self.url, "title": "Jobs", "text": f"Physiotherapist, Udaipur, Rs 45,000 a month, 2-5 years ({self.url})"}
        return {"url": self.url, "title": "Jobs"}


class App:
    def __init__(self, llm):
        self.state = type("S", (), {})()
        self.state.llm, self.state.browsers, self.state.pool = llm, Browsers(), None


ROW = {"id": "00000000-0000-0000-0000-0000000000aa", "tenant_id": "00000000-0000-0000-0000-0000000000bb", "trust": "TRUSTED",
       "party_id": None, "files": [], "messages": [], "grants": []}


async def record(pool, row, usage):
    pass


def job(app):
    return browse.run(app, ROW, {"goal": "physiotherapist jobs Rs 40k+"}, lambda: al._ctx(ROW, "c1", app.state.browsers), record,
                      tools.TOOL_NAMES)


async def test_open_then_read_in_one_step_reads_the_new_page():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://jobs.example/a"}, {"action": "text"}]), say("done"))
    app = App(llm)
    await job(app)
    assert [a["action"] for a in app.state.browsers.steps] == ["navigate", "text"]
    assert "Rs 45,000" in llm.seen[1][-1]["content"]                       # the helper saw the page's words


async def test_a_click_after_opening_a_page_still_waits_to_look_first():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://jobs.example/a"}, {"action": "click", "ref": 3}]), say("done"))
    app = App(llm)
    await job(app)
    assert [a["action"] for a in app.state.browsers.steps] == ["navigate"]    # its refs are new: look first


async def test_what_the_helper_noted_stays_in_front_of_it_after_it_moves_on():
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://jobs.example/a"}, {"action": "text"}]),
              call("act", cid="c2", actions=[{"action": "navigate", "url": "https://jobs.example/b"}, {"action": "text"}],
                   noted="Physiotherapist, Udaipur, Rs 45,000/month, 2-5 yrs (https://jobs.example/a)"),
              call("act", cid="c3", actions=[{"action": "navigate", "url": "https://jobs.example/c"}]),
              say("Physiotherapist, Udaipur, Rs 45,000/month (https://jobs.example/a)"))
    out = await job(App(llm))
    later = llm.seen[2][1]["content"]
    assert "Facts you noted so far" in later and "Rs 45,000/month, 2-5 yrs (https://jobs.example/a)" in later
    assert "jobs.example/a" not in llm.seen[2][-1]["content"]              # the page itself is gone; the note is not
    assert "45,000" in out["found"]


def test_a_page_with_hundreds_of_links_still_shows_its_own_words():
    view = browse.page_view({"url": "https://jobs.example/j1", "page": "\n".join(f'[{i}] link "Other job {i}"' for i in range(400)),
                             "text": "Job details: Physiotherapist, pay Rs 45,000. " + "More. " * 2000})
    assert "pay Rs 45,000" in view and len(view) <= browse.PAGE_CHARS + 200


async def test_the_helpers_own_repeat_rule_is_never_reported_as_the_site_refusing():
    same = call("act", actions=[{"action": "click", "ref": 7}])
    llm = LLM(call("act", actions=[{"action": "navigate", "url": "https://jobs.example/a"}]), same, same, same, say("done"))
    app = App(llm)
    await job(app)
    turned_back = llm.seen[4][-1]["content"]
    assert "the site did not refuse" in turned_back
