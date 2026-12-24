"""A click that would commit the person is held back by what it sends, whatever the button is called; looking around stays free.
Real Chromium on made-up pages answered from memory: nothing reaches the internet."""
import asyncio
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
mb = pytest.importorskip("smara_bridge")
playwright = pytest.importorskip("playwright.async_api")

from src.agent.policy import SessionCtx, step_leave  # noqa: E402
from src.box import session_worker as sw  # noqa: E402
from src.box.click_guard import ClickGuard  # noqa: E402
from src.box.tools import hold_back  # noqa: E402

SHOP = """<!doctype html><html><head><title>Shop</title></head><body>
<label>Search <input type="search" aria-label="Search"></label>
<label>Flat number <input id="flat" aria-label="Flat number"></label>
<script>
const post = (path, body, how) => fetch(path, {method: how || 'POST', body: JSON.stringify(body || {})}).catch(() => {});
setTimeout(() => post('/api/v3/heartbeat'), 30); const beat = () => post('/api/v3/heartbeat');
</script>
<button onclick="post('/api/v2/x9', {id: 77})">%s</button>
<button onclick="post('/api/cart/add', {id: 1})">Add to basket</button>
<button onclick="post('/api/products/list', {page: 2})">Show more</button>
<button onclick="beat()">Offers</button>
<button onclick="post('/graphql', {query: 'mutation Place { place { id } }'})">Next</button>
<button onclick="post('/graphql', {query: 'query Items { items { id } }'}, 'PUT')">Tick</button>
<a href="/other">Other page</a>
<script>
const away = (url, body, headers) => fetch(url, {method: 'POST', mode: headers ? 'cors' : 'no-cors', headers, body: JSON.stringify(body)}).catch(() => {});
const beacon = () => { const f = document.createElement('form'), i = document.createElement('iframe'); i.name = 'b'; document.body.append(i, f);
  f.target = 'b'; f.method = 'post'; f.action = 'https://ads.example/tr/'; f.submit(); };
setTimeout(() => post('/gate', {operationName: 'Home'}), 30);
</script>
<button onclick="away('https://count.example/beaconData', {click: 1}); beacon()">Details</button>
<button onclick="away('https://pay.example/v1/x9', {id: 1}, {'x-session-id': 'made-up'})">Later</button>
<button onclick="navigator.sendBeacon('/1/events/x', '{}'); post('https://track.shop.example/imlytics/events')">Photos</button>
<a href="/other" target="_blank">New tab</a>
<button onclick="post('/gate', {operationName: 'Home'})">Home</button>
<button onclick="post('/gate', {operationName: 'PlaceOrder'})">Go on</button>
<form method="post" action="/r/81"><button>Proceed</button></form>
</body></html>"""
OTHER = "<!doctype html><title>Other</title><h1>Other</h1><script>fetch('/api/v2/boot',{method:'POST'}).catch(()=>{})</script>"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    """These pages are ready at once: the engine's patience with slow sites has its own tests."""
    async def settle(page, *a, **k):
        await page.wait_for_timeout(250)
    monkeypatch.setattr(mb, "settle", settle)
    monkeypatch.setattr(mb, "wait_for_effect", settle)      # a click here changes nothing on the page to wait for


class Site:
    """The browser with the guard as the worker sets it up, on https://shop.example."""

    def __init__(self, page, guard, sent):
        self.page, self.guard, self.sent = page, guard, sent

    async def step(self, action, name="", leave="ask", **cmd):
        if name:
            seen = await sw.handle(self.page, {"action": "read"}, self.guard)
            m = re.search(r'\[(\d+)\] \S+ "' + re.escape(name), str(seen.get("page")))
            assert m, seen
            cmd["ref"] = m.group(1)
        return await sw.handle(self.page, {"action": action, "leave": leave, **cmd}, self.guard)


def on_site(steps, word="Confirm", signed_in=()):
    async def go():
        async with playwright.async_playwright() as p:
            exe = mb.find_browser("auto")
            browser = await p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
            ctx = await browser.new_context(service_workers="block")
            guard, sent = ClickGuard(mb.request_effect, signed_in), []

            async def answer(route):
                r = route.request
                if not guard.allows(r):
                    return await hold_back(route)
                if r.method != "GET":
                    sent.append(r.url.split("shop.example")[-1])
                    return await route.fulfill(status=200, body="{}", headers={"access-control-allow-origin": "*", "access-control-allow-headers": "*"})
                await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=OTHER if "/other" in r.url else SHOP % word)
            await ctx.route("**/*", answer)
            page = await ctx.new_page()
            guard.begin({"action": "navigate", "url": "https://shop.example/"}, page.url)
            await page.goto("https://shop.example/")
            while not {"/api/v3/heartbeat", "/gate"} <= set(sent):
                await page.wait_for_timeout(50)
            sent.clear()
            try:
                return await steps(Site(page, guard, sent))
            finally:
                await browser.close()
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        return loop.run_until_complete(go())
    finally:
        loop.close()


@pytest.mark.parametrize("word", ["Confirm", "भुगतान करें", "ચૂકવણી કરો", "✓"])
def test_a_commit_is_held_back_whatever_the_button_says_and_goes_through_once_approved(word):
    async def steps(site):
        await site.step("fill", "Flat number", leave="look", value="B-204 Green Park")
        out = await site.step("click", word)
        assert out["stopped_before_sending"]["site"] == "shop.example" and site.sent == []
        out = await site.step("click", word, leave="all")
        assert "stopped_before_sending" not in out and site.sent == ["/api/v2/x9"]
        assert (await site.step("click", word))["stopped_before_sending"] and len(site.sent) == 1       # one Yes is for one click
    on_site(steps, word)


def test_with_no_sign_in_and_nothing_given_every_click_is_free():
    async def steps(site):
        await site.step("fill", "Search", leave="look", value="atta", search=True)
        for name in ("Confirm", "Add to basket", "Show more", "Next"):
            assert "stopped_before_sending" not in await site.step("click", name)
        assert len(site.sent) == 4
    on_site(steps)


def test_a_signed_in_site_still_lets_smara_look_around():
    async def steps(site):
        for name in ("Add to basket", "Show more", "Offers", "Other page"):
            assert "stopped_before_sending" not in await site.step("click", name), name
        assert site.sent == ["/api/cart/add", "/api/products/list", "/api/v3/heartbeat", "/api/v2/boot"]
    on_site(steps, signed_in=["shop.example"])


@pytest.mark.parametrize("name", ["Confirm", "Next", "Tick"])
def test_on_a_signed_in_site_a_change_waits(name):
    async def steps(site):
        assert (await site.step("click", name))["stopped_before_sending"] and site.sent == []
    on_site(steps, signed_in=["shop.example"])


def test_a_held_back_form_leaves_the_page_ready_for_the_approved_click():
    async def steps(site):
        assert (await site.step("click", "Proceed"))["stopped_before_sending"]["what"] == "form" and site.sent == []
        await site.step("click", "Proceed", leave="all")
        assert site.sent == ["/r/81"]
    on_site(steps, signed_in=["shop.example"])


def test_advertisers_told_about_a_click_do_not_make_it_ask():
    async def steps(site):
        assert "stopped_before_sending" not in await site.step("click", "Details")
        assert sorted(site.sent) == ["https://ads.example/tr/", "https://count.example/beaconData"]
        assert "stopped_before_sending" not in await site.step("click", "Home")
        assert "stopped_before_sending" not in await site.step("click", "Photos")
        assert {"/1/events/x", "/imlytics/events"} <= set(site.sent)
        assert (await site.step("click", "New tab"))["title"] == "Other"             # a new tab's first request is judged, not left hanging
    on_site(steps, signed_in=["shop.example"])


@pytest.mark.parametrize("name", ["Later", "Go on"])
def test_another_site_told_who_the_person_is_and_an_order_sent_to_the_usual_address_wait(name):
    async def steps(site):
        assert (await site.step("click", name))["stopped_before_sending"]
    on_site(steps, signed_in=["shop.example"])


def test_what_the_person_types_themselves_makes_the_site_know_them():
    guard = ClickGuard(mb.request_effect)
    guard.begin({"action": "person_type", "text": "x"}, "https://www.shop.example/login")
    assert guard.knows == {"shop.example"} and guard.typed == []


def test_a_site_that_was_given_details_still_knows_the_person_after_another_site():
    guard = ClickGuard(mb.request_effect)
    guard.begin({"action": "fill", "value": "B-204 Green Park"}, "https://shop.example/address")
    guard.begin({"action": "navigate", "url": "https://other.example/"}, "https://shop.example/address")
    assert guard.typed == [] and guard.knows == {"shop.example"}


def test_which_steps_only_look():
    def leave(control, action="click", **a):
        ctx = SessionCtx(id="s", tenant_id="t", trust="TRUSTED", controls=f"[7] {control}")
        return step_leave({"action": action, "ref": "7", **a}, ctx)
    assert leave('button "Reject all"') == "all"
    assert {leave('button "Search"'), leave('option "Jaipur"'), leave('textbox "Name"', "fill", value="x")} == {"look"}
    assert {leave('button "Confirm"'), leave('button "भुगतान करें"'), leave('link "Offers"')} == {"ask"}
