"""Search forms the way travel and shopping sites draw them, on local pages (no real sites, no per-site rules):
a "From" box that is really a div until you click it, and a suggestion list drawn in front of the choice the agent picked.
Both failed on real sites on 5 Dec 2026 and cost many steps. Also: a site that refuses the browser says so plainly.

Needs Playwright and a Chromium-family browser (Brave/Chrome/Edge, or Playwright's own Chromium)."""
import asyncio
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bridge"))
mb = pytest.importorskip("smara_bridge")
playwright = pytest.importorskip("playwright.async_api")

FORM = """<!doctype html><html><head><title>Fly Demo</title>
<style>
  #from-box{border:1px solid #999;padding:8px;width:240px;cursor:pointer}
  #from-input{display:none;width:220px}
  .list{position:absolute;top:120px;left:10px;background:#fff;border:1px solid #333;width:300px;margin:0;padding:0;list-style:none}
  .list li{padding:6px;cursor:pointer}
  #cover{position:absolute;top:120px;left:10px;width:300px;background:#fff;margin:0;padding:0;list-style:none;z-index:5}
  #cover li{padding:6px;cursor:pointer}
</style></head><body>
<h1>Book a flight</h1>
<div id="from-box" role="combobox" tabindex="0" aria-label="Departure From"
     onclick="this.querySelector('span').hidden=true; const i=document.getElementById('from-input'); i.style.display='block'; i.focus()">
  <span>Where from?</span><input id="from-input" aria-label="Type a city">
</div>
<ul class="list" id="under" hidden><li>HYD Hyderabad</li><li>HDD Hyderabad Sindh</li></ul>
<ul id="cover" hidden><li onclick="document.getElementById('picked').textContent='Picked: HYD'">HYD Hyderabad</li></ul>
<p id="picked"></p>
<script>
  document.getElementById('from-input').addEventListener('input', e => {
    const show = e.target.value.toLowerCase().startsWith('hyd');
    document.getElementById('under').hidden = !show;   // the list the page's controls read from
    document.getElementById('cover').hidden = !show;   // the same choice drawn again on top, as many sites do
  });
</script></body></html>"""


@pytest.fixture(scope="module")
def run():
    async def go(steps):
        async with playwright.async_playwright() as p:
            exe = mb.find_browser("auto")
            browser = await p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
            page = await browser.new_page(viewport={"width": 1280, "height": 800})
            await page.set_content(FORM)
            try:
                return await steps(page)
            finally:
                await browser.close()

    def drive(steps):
        loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
        try:
            return loop.run_until_complete(go(steps))
        finally:
            loop.close()
    return drive


def ref(page_text: str, role: str, name: str) -> int:
    m = re.search(r"\[(\d+)\] " + re.escape(role) + ' "' + re.escape(name) + '"', page_text)
    assert m, f"{role} {name!r} not in:\n{page_text}"
    return int(m.group(1))


def test_typing_into_a_box_that_is_a_div_until_clicked_and_picking_from_a_list_in_front(run):
    async def steps(page):
        r = await mb.handle(page, {"action": "read"})
        box = ref(r["page"], "combobox", "Departure From")
        r = await mb.handle(page, {"action": "fill", "ref": box, "value": "Hyderabad"})
        assert "error" not in r, r.get("error")
        assert await page.locator("#from-input").input_value() == "Hyderabad"
        # the agent picks the choice from the list it read; the same choice is drawn on top of it
        r = await mb.handle(page, {"action": "click", "text": "HYD Hyderabad"})
        assert "error" not in r, r.get("error")
        assert await page.locator("#picked").inner_text() == "Picked: HYD"
        return r
    run(steps)


def test_a_ref_click_on_a_choice_drawn_again_in_front_presses_the_copy_in_front(run):
    async def steps(page):
        await page.evaluate("document.getElementById('under').hidden = false; document.getElementById('cover').hidden = false")
        r = await mb.handle(page, {"action": "read"})
        under = [int(m) for m in re.findall(r'\[(\d+)\] clickable "HYD Hyderabad', r["page"])]
        assert under
        for n in under:                             # whichever copy the agent picked by ref, the visible one is pressed
            await page.evaluate("document.getElementById('picked').textContent = ''")
            r = await mb.handle(page, {"action": "click", "ref": n})
            assert "error" not in r, r.get("error")
            assert await page.locator("#picked").inner_text() == "Picked: HYD"
        return r
    run(steps)


def test_a_click_that_something_covers_says_what_covers_it():
    out = mb.failure(RuntimeError('COVERED:div "Sign up and save 10%"'), "click 12")
    assert "Sign up and save 10%" in out["error"] and "in front of" in out["error"]


@pytest.mark.parametrize("err", ["net::ERR_HTTP2_PROTOCOL_ERROR at https://www.example-air.in/",
                                 "net::ERR_CONNECTION_RESET at https://shop.example/"])
def test_a_site_that_refuses_the_browser_is_named_so_and_not_retried(err):
    out = mb.failure(RuntimeError(err), "navigate")
    assert out.get("refused") is True and "Do not try this site again" in out["error"]


CALENDAR = """<!doctype html><html><head><title>Pick a date</title></head><body>
<div class="cal"><div class="month"><div class="title">December 2026</div>
  <table><tr><td><a href="#" onclick="document.title='7 Dec'">7</a></td><td><a href="#" onclick="document.title='8 Dec'">8</a></td></tr></table></div>
<div class="month"><div class="title">January 2027</div>
  <table><tr><td><a href="#" onclick="document.title='7 Jan'">7</a></td><td><a href="#" onclick="document.title='8 Jan'">8</a></td></tr></table></div></div>
<table class="ui"><tr><td data-month="11" data-year="2026"><a href="#">9</a></td></tr></table>
</body></html>"""


def test_calendar_days_are_named_with_their_month_so_the_right_8_is_picked():
    async def go():
        async with playwright.async_playwright() as p:
            exe = mb.find_browser("auto")
            browser = await p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
            page = await browser.new_page()
            await page.set_content(CALENDAR)
            try:
                r = await mb.handle(page, {"action": "read"})
                assert 'link "8 December 2026"' in r["page"] and 'link "8 January 2027"' in r["page"]
                assert 'link "9 December 2026"' in r["page"]                    # from the cell's data-month / data-year
                r = await mb.handle(page, {"action": "click", "ref": ref(r["page"], "link", "8 January 2027")})
                assert await page.title() == "8 Jan"
            finally:
                await browser.close()
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        loop.run_until_complete(go())
    finally:
        loop.close()


BACKDROP = """<!doctype html><html><head><title>Pick a city</title>
<style>#scrim{position:fixed;inset:0;z-index:9;background:transparent}
  ul{position:absolute;top:80px;left:10px;width:280px;list-style:none;margin:0;padding:0;background:#fff}
  li{padding:6px} li.hl{background:#ddd}</style></head><body>
<input id="city" aria-label="From" aria-controls="sugs" aria-autocomplete="list">
<ul id="sugs" role="listbox"><li role="option" id="o1">BDQ Vadodara</li><li role="option" id="o2">AMD Ahmedabad</li></ul>
<div id="scrim"></div><p id="picked"></p>
<script>
  const c = document.getElementById('city'), opts = [...document.querySelectorAll('[role=option]')]; let at = -1;
  c.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown') { at = Math.min(at + 1, opts.length - 1); }
    if (e.key === 'ArrowUp') { at = Math.max(at - 1, -1); }
    opts.forEach((o, i) => o.className = i === at ? 'hl' : '');
    c.setAttribute('aria-activedescendant', at < 0 ? '' : opts[at].id);
    if (e.key === 'Enter' && at >= 0) document.getElementById('picked').textContent = 'Picked: ' + opts[at].textContent;
  });
</script></body></html>"""


def test_a_choice_under_a_clear_backdrop_is_picked_with_the_keys_from_the_box_being_typed_in():
    async def go():
        async with playwright.async_playwright() as p:
            exe = mb.find_browser("auto")
            browser = await p.chromium.launch(headless=True, **({"executable_path": exe} if exe else {}))
            page = await browser.new_page()
            await page.set_content(BACKDROP)
            try:
                await page.focus("#city")
                r = await mb.handle(page, {"action": "read"})
                r = await mb.handle(page, {"action": "click", "ref": ref(r["page"], "option", "AMD Ahmedabad")})
                assert "error" not in r, r.get("error")
                assert await page.locator("#picked").inner_text() == "Picked: AMD Ahmedabad"
            finally:
                await browser.close()
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        loop.run_until_complete(go())
    finally:
        loop.close()


SWAP = """<!doctype html><title>Swap</title><p>""" + "A box that changes when you click it. " * 12 + """</p>
<input aria-label="Search all" type="search" onfocus="swap(this,'search')"><input aria-label="Nickname" onfocus="swap(this,'password')">
<script>function swap(old,type){if(old.dataset.done)return;setTimeout(()=>{const n=document.createElement('input');n.type=type;n.dataset.done=1;
n.setAttribute('aria-label',old.getAttribute('aria-label'));n.setAttribute('role','combobox');old.replaceWith(n);n.focus()},120)}</script>"""


def test_a_box_the_site_replaces_when_it_is_clicked_is_still_filled(tmp_path):
    """18 Dec 2026: Wikipedia puts a new search box in place of the clicked one; every fill of it timed out after 15 s."""
    page_file = tmp_path / "swap.html"
    page_file.write_text(SWAP, encoding="utf-8")

    async def go():
        async with playwright.async_playwright() as p:
            options = {"executable_path": found} if (found := mb.find_browser("auto")) else {}
            browser = await p.chromium.launch(headless=True, **options)
            page = await browser.new_page()
            await page.goto(page_file.as_uri())
            await mb.observe(page)
            done = await mb.handle(page, {"action": "fill", "selector": "Search all", "value": "Amber Fort"})
            typed = await page.evaluate("() => document.querySelector('[aria-label=\"Search all\"]').value")
            secret = await mb.handle(page, {"action": "fill", "selector": "Nickname", "value": "Ravi the great"})
            await browser.close()
            return done, typed, secret

    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    try:
        done, typed, secret = loop.run_until_complete(go())
    finally:
        loop.close()
    assert "error" not in done and typed == "Amber Fort"
    assert "replaced that box" in secret["error"]             # it never carries on in a box that became a secret one
