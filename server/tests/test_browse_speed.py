"""Browser speed, from real chats on 5 Dec 2026: one job search took 31 minutes, about 8 s a browser step.
- A step waited up to 4 s for network quiet that sites with ads and widgets never reach (a scroll included).
- The web helper waited and looked again after every new page, even a page that was plainly done.
- Sites that had turned the cloud browser away ("Just a moment...") were opened again and again in the same chat.
Local pages and fakes only: no real sites."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

from src.agent import browse
from src.bridge import device

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))


# ---------------------------------------------------------------- the engine on local pages

def drive(html: str, steps, busy_network: bool = False):
    mb = pytest.importorskip("smara_bridge")
    pw = pytest.importorskip("playwright.async_api")

    async def go():
        async with pw.async_playwright() as p:
            exe = mb.find_browser("auto")
            try:
                browser = await p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
            except Exception as e:
                pytest.skip(f"no Chromium here: {e}")
            page = await browser.new_page()

            async def slow(route):                    # an ad or analytics call that never lets the network go quiet
                await asyncio.sleep(0.3)
                await route.fulfill(body="ok")
            await page.route("**/poll*", slow)
            await page.route("https://demo.test/", lambda r: r.fulfill(body=html, content_type="text/html"))
            await page.goto("https://demo.test/")
            try:
                return await steps(mb, page)
            finally:
                await browser.close()

    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        return loop.run_until_complete(go())
    finally:
        loop.close()


NEVER_QUIET = """<!doctype html><title>Shop</title><body><h1>Flights</h1><p>""" + "Fares and times. " * 40 + """</p>
<script>setInterval(() => fetch('/poll?' + Math.random()), 150)</script></body>"""


def test_a_page_that_is_never_network_quiet_settles_in_well_under_the_old_four_seconds():
    async def steps(mb, page):
        started = time.monotonic()
        await mb.settle(page)
        settled = time.monotonic() - started
        started = time.monotonic()
        await mb.handle(page, {"action": "scroll", "value": "down"})
        return settled, time.monotonic() - started
    settled, scrolled = drive(NEVER_QUIET, steps)
    assert settled < 2.6, settled                   # was 4 s of network wait + 1 s of text checks
    assert scrolled < 2.6, scrolled                 # a scroll waited for network quiet too


SPINNER = """<!doctype html><title>Results</title><body><h1>Flights</h1><p>""" + "Header and footer text. " * 30 + """</p>
<div id="spin" class="loader" style="width:40px;height:40px;background:#ccc">.</div><div id="res"></div>
<script>setTimeout(() => { document.getElementById('spin').remove();
  document.getElementById('res').textContent = 'IndiGo 6E 2405 08:40 Rs 7,399'; }, 1800)</script></body>"""


def test_a_page_showing_a_spinner_is_waited_for_and_says_it_is_still_loading():
    async def steps(mb, page):
        first = await mb.still_loading(page)
        await mb.settle(page, idle_ms=0)
        text = await page.evaluate("() => document.body.innerText")
        return first, "6E 2405" in text, await mb.still_loading(page)
    first, results_in, later = drive(SPINNER, steps)
    assert first is True and results_in and later is False


WALL = """<!doctype html><title>Just a moment...</title><body><p>Verifying you are human. This may take a few seconds.</p></body>"""


def test_a_checking_your_browser_page_is_named_as_a_site_that_refuses_the_browser():
    async def steps(mb, page):
        return await page.evaluate(mb.SIGNALS_JS)
    assert "blocked" in drive(WALL, steps)


# ---------------------------------------------------------------- the web helper does not wait on a finished page

class Browsers:
    def __init__(self, later):
        self.later, self.calls = later, []

    def page(self, sid):
        return {}

    async def step(self, sid, args, tenant_id=None, **kw):
        self.calls.append(args["action"])
        return self.later.pop(0) if args["action"] == "read" and self.later else {}


def job(browsers):
    app = type("A", (), {"state": type("S", (), {"browsers": browsers})()})()
    return browse.Job(app, {"id": "s", "tenant_id": "t"}, {"goal": "x"}, None, None, set())


async def test_a_finished_page_is_read_at_once_and_a_loading_one_is_looked_at_again():
    done = {"url": "https://a.test/", "text": "x" * 4000}
    b = Browsers([])
    assert await job(b).loaded(done) == done and b.calls == []
    b = Browsers([{"url": "https://a.test/", "text": "x" * 900, "loading": True}, {"url": "https://a.test/", "text": "x" * 950}])
    out = await job(b).loaded({"url": "https://a.test/", "text": "frame", "loading": True})
    assert b.calls.count("read") == 2 and "loading" not in out


# ---------------------------------------------------------------- a site that turned the cloud browser away is not tried again

class Cloud:
    def __init__(self):
        self.opened = []

    def alive(self, sid):
        return True

    def page(self, sid):
        return {}

    async def step(self, sid, args, tenant_id=None, **kw):
        url = args.get("url", "")
        self.opened.append(url)
        if "indeed" in url:
            return {"url": url, "title": "Just a moment...", "needs_owner": ["blocked"]}
        return {"url": url, "title": "ok"}

    async def close(self, sid):
        pass


async def test_a_site_that_refused_is_not_opened_again_in_the_same_chat(monkeypatch):
    cloud = Cloud()
    router = device.BrowserRouter(None, cloud)
    first = await router.step("chat", {"action": "navigate", "url": "https://in.indeed.com/jobs?q=physio"})
    assert "blocked" in first["needs_owner"]
    again = await router.step("chat", {"action": "navigate", "url": "https://www.in.indeed.com/q-physio.html"})
    assert again.get("refused") and "earlier in this chat" in again["error"] and len(cloud.opened) == 1
    other = await router.step("chat", {"action": "navigate", "url": "https://www.shine.com/jobs"})
    assert other["title"] == "ok"
    elsewhere = await router.step("other-chat", {"action": "navigate", "url": "https://in.indeed.com/"})
    assert "needs_owner" in elsewhere                       # another chat tries for itself
    later = time.monotonic() + device.BrowserRouter.WALL_FOR_S + 1
    monkeypatch.setattr(device.time, "monotonic", lambda: later)
    await router.step("chat", {"action": "navigate", "url": "https://in.indeed.com/"})
    assert cloud.opened.count("https://in.indeed.com/") == 2   # after a while it may be tried again


def test_a_site_is_its_address_without_www():
    assert device.site_of("https://www.Shine.com/x") == "shine.com" and device.site_of("indeed.com/q") == "indeed.com"
    assert device.site_of("") == ""


# ---------------------------------------------------------------- a lookup has a time limit, and a request a number of them

async def test_a_lookup_stops_at_its_time_limit_with_what_it_has(monkeypatch):
    monkeypatch.setattr(browse, "MAX_SECONDS", -1)              # already over: it must not ask the model for another step
    j = job(Browsers([]))
    j.app.state.llm = None                                       # any model call would fail
    out = await j.run()
    assert out["unfinished"].endswith("found so far") and out["model_calls"] == 0 and "seconds" in out


def test_a_fourth_lookup_for_one_request_is_turned_back():
    from src import agent_loop as al

    def lookup(i):
        return [{"role": "assistant", "content": "", "tool_calls": [{"id": f"b{i}", "function": {"name": "browse", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": f"b{i}", "content": "{}"}]
    asked = [{"role": "system", "content": "s"}, {"role": "user", "content": "find physiotherapy jobs paying 40k+"}]
    msgs = asked + lookup(1) + lookup(2) + lookup(3)[:1]
    assert al.enough_lookups(msgs) is None                       # the third runs
    msgs = asked + lookup(1) + lookup(2) + lookup(3) + lookup(4)[:1]
    assert "Answer now" in al.enough_lookups(msgs)["error"]
    msgs += [{"role": "tool", "tool_call_id": "b4", "content": "{}"}, {"role": "user", "content": "now look for Jaipur only"}] + lookup(5)[:1]
    assert al.enough_lookups(msgs) is None                       # a new request starts again


class Pages(Cloud):
    """Answers each address with what the test says it shows."""
    def __init__(self, shows):
        super().__init__()
        self.shows = shows

    async def step(self, sid, args, tenant_id=None, **kw):
        url = args.get("url", "")
        self.opened.append(url)
        return {"url": url, **self.shows(url)}


async def test_a_page_full_of_content_with_a_captcha_box_on_a_form_is_not_a_wall():
    cloud = Pages(lambda url: {"title": "Jobs", "needs_owner": ["captcha"], "text": "Physiotherapist, Pune, Rs 45,000 " * 80})
    router = device.BrowserRouter(None, cloud)
    for _ in range(2):
        out = await router.step("chat", {"action": "navigate", "url": "https://jobs.example/list"})
    assert "error" not in out and len(cloud.opened) == 2


async def test_a_refused_connection_is_a_wall_only_the_second_time():
    cloud = Pages(lambda url: {"error": "the site refused this browser (net::ERR_CONNECTION_RESET)", "refused": True})
    router = device.BrowserRouter(None, cloud)
    for _ in range(3):
        out = await router.step("chat", {"action": "navigate", "url": "https://flaky.example/"})
    assert len(cloud.opened) == 2 and "earlier in this chat" in out["error"]


async def test_a_spinner_that_never_goes_away_is_looked_at_once_not_three_times():
    stuck = {"url": "https://a.test/", "text": "x" * 900, "loading": True}
    b = Browsers([dict(stuck), dict(stuck), dict(stuck)])
    await job(b).loaded(dict(stuck))
    assert b.calls.count("read") == 1


# ---------------------------------------------------------------- what a click may send reaches the real browser through the router

def test_the_router_takes_every_setting_the_browser_takes():
    """24 Dec 2026: the browser began taking `leave` and `search` and the router in front of it did not, so every page step in a
    chat or a reminder failed with a TypeError. The fakes in these tests took **kw and hid it."""
    import inspect
    from src.box.browser_session import BrowserSessions
    browser = set(inspect.signature(BrowserSessions.step).parameters) - {"by_person"}      # the sign-in link calls the browser itself
    assert browser <= set(inspect.signature(device.BrowserRouter.step).parameters)


async def test_what_a_click_may_send_is_passed_on_unchanged():
    seen = []

    class Exact(Cloud):
        async def step(self, sid, args, tenant_id=None, by_person=False, leave="ask", search=False):
            seen.append((leave, search))
            return {"url": args.get("url", ""), "title": "ok"}
    router = device.BrowserRouter(None, Exact())
    await router.step("chat", {"action": "navigate", "url": "https://shop.example/"})
    await router.step("chat", {"action": "click", "ref": 3}, leave="all")
    await router.step("chat", {"action": "fill", "ref": 2, "value": "atta"}, leave="look", search=True)
    assert seen == [("ask", False), ("all", False), ("look", True)]
