"""Smara's own browser keeps going: several steps in one call, a redrawn page, a closed tab or window, a failed step.

Each case is one that stopped a real job between 12 and 17 December 2026. Real Chromium on a made-up site served from this test.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest

from smara import agent_audit, smara_bridge
from smara.native_browser import MAX_STEPS, NativeBrowser, approval_mode, serve
from smara.native_browser_control import set_mode

PAGE = """<!doctype html><title>Trips</title><h1>Trips</h1><p>""" + "Trains and times for a made-up railway. " * 12 + """</p>
<form method="get" action="/search"><input name="from" aria-label="From"><input name="to" aria-label="To">
<select name="class" aria-label="Class"><option>Any</option><option>Sleeper</option></select><button>Find trains</button></form>
<button id="menu" onclick="document.querySelector('#items').hidden=false">View</button>
<div id="items" role="menu" hidden><div role="menuitem" tabindex="0" onclick="document.querySelector('#view').textContent='month view'">Month</div></div><p id="view">week view</p>
<div id="days"><button onclick="count('day')">Tuesday</button></div>
<button id="redraw" onclick="const d=document.querySelector('#days'); d.innerHTML=d.innerHTML">Reload days</button>
<button id="wizard" onclick="this.textContent='Continue to seats'; count('wizard')">Next</button>
<button onclick="count('added')">Add to list</button><p id="counts">{}</p>
<button onclick="document.querySelector('#cover').hidden=false">Show banner</button>
<button id="under" style="position:fixed;left:20px;bottom:20px">Under</button>
<div id="cover" hidden style="position:fixed;left:0;right:0;bottom:0;height:120px;background:#eee;z-index:9">Cookies help us <button onclick="this.parentNode.hidden=true">Hide banner</button></div>
<button onclick="window.open('/popup')">Choose a station</button>
<button id="send" onclick="fetch('/api/send',{method:'POST',body:'hi'})">Send message</button>
<button onclick="fetch('/api/save',{method:'POST',body:'x'})">Quietly keep</button>
<script>const seen={}; function count(k){seen[k]=(seen[k]||0)+1; document.querySelector('#counts').textContent=JSON.stringify(seen)}</script>"""
# A box that the site replaces with another one the moment it is clicked, as Wikipedia does; the second becomes a password box.
SWAP = "<!doctype html><title>Swap</title><p>" + "A box that changes. " * 20 + """</p>
<input aria-label="Search all" type="search" onfocus="swap(this,'search')"><input aria-label="Nickname" onfocus="swap(this,'password')">
<script>function swap(old,type){if(old.dataset.done)return;setTimeout(()=>{const n=document.createElement('input');n.type=type;n.dataset.done=1;
n.setAttribute('aria-label',old.getAttribute('aria-label'));n.setAttribute('role','combobox');old.replaceWith(n);n.focus()},120)}</script>"""
# The place where most sites keep their search button, and where Smara's own bar is drawn.
TOP = "<!doctype html><title>Top</title><button style='position:fixed;top:0;left:30%;width:40%;height:34px' onclick=\"n=(window.n||0)+1;document.title='pressed '+n\">Search</button><p style='margin-top:60px'>" + "A page with a top bar. " * 20 + "</p>"
POPUP = "<!doctype html><title>Stations</title><p>" + "Every station on the line. " * 14 + "</p><button onclick=\"window.close()\">Jaipur Junction</button>"


@pytest.fixture(scope="module")
def site():
    posts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_GET(self):
            path = urlsplit(self.path)
            body = {"/": PAGE, "/popup": POPUP, "/swap": SWAP, "/top": TOP}.get(path.path, f"<!doctype html><title>{path.path}</title><p>{json.dumps(parse_qs(path.query))} {'Results. ' * 40}</p><button>Back to trips</button>")
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(body.encode())
        def do_POST(self):
            posts.append(self.path); self.rfile.read(int(self.headers.get("Content-Length") or 0)); self.send_response(204); self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "posts": posts}
    server.shutdown(); server.server_close()


@pytest.fixture(scope="module")
def shared(site, tmp_path_factory):
    home = tmp_path_factory.mktemp("state")
    patch = pytest.MonkeyPatch()
    for name, value in (("SMARA_DESKTOP_STATE", home / "desktop.json"), ("SMARA_AUDIT_DIR", home / "audit"), ("SMARA_BRIDGE_HOME", home / "bridge")):
        patch.setenv(name, str(value))
    patch.delenv("SMARA_BROWSER_PROFILE", raising=False)
    patch.setattr("smara.native_browser._is_public_http_url", lambda url: url.startswith(site["base"] + "/") or url == site["base"])
    allowed = smara_bridge.url_allowed
    patch.setattr(smara_bridge, "url_allowed", lambda url, private=False: None if url.startswith(site["base"]) else allowed(url, private))
    browser = NativeBrowser(home, [site["base"]], {"max_actions": 500})
    yield browser
    browser.engine.shutdown(); patch.undo()


@pytest.fixture
def browser(shared, site):
    site["posts"].clear(); set_mode("normal"); agent_audit.delete(None)
    shared.typed, shared.allow_writes, shared.ran = [], False, []
    return shared


def open_page(browser, site, path="/"):
    return browser.call("browser_open", {"url": site["base"] + path})


def ref(page, label):
    return next(key for key, item in page["elements"].items() if item["name"] == label)


def step(page, label, action="click", value=None):
    return {"ref": ref(page, label), "action": action, **({} if value is None else {"value": value})}


def steps(browser, page, *wanted):
    return browser.call("browser_steps", {"observation_id": page["observation_id"], "steps": list(wanted)})


def act(browser, page, label, action="click", value=None, tool="browser_act"):
    return browser.call(tool, {"observation_id": page["observation_id"], **step(page, label, action, value)})


# ---- several steps in one call

def test_a_form_is_filled_and_searched_in_one_call(browser, site):
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "From", "fill", "Jaipur"), step(page, "To", "fill", "Pune"), step(page, "Class", "select", "Sleeper"), step(page, "Find trains"))
    assert done["steps_done"] == done["steps_asked"] == 4 and "stopped" not in done
    assert "/search" in done["url"] and all(word in done["text"] for word in ("Jaipur", "Pune", "Sleeper"))
    assert [item["action"] for item in done["did"]] == ["fill", "fill", "select", "click"] and site["posts"] == []
    rows = [row for row in agent_audit.entries(limit=20) if row["kind"] == "browser"]
    assert len(rows) == 4 and all(row["action"] == "browser_act" for row in rows)            # each step is in the activity log by itself


def test_a_menu_item_that_appears_later_is_chosen_by_its_name(browser, site):
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "View"), {"ref": '"Month"', "action": "click"})
    assert done["steps_done"] == 2 and "month view" in done["text"]


def test_steps_stop_at_one_that_sends_and_keep_what_was_done(browser, site):
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "From", "fill", "Jaipur"), step(page, "Send message"), step(page, "Add to list"))
    assert done["steps_done"] == 1 and "browser_act_confirmed" in done["stopped"] and site["posts"] == []
    assert "added" not in done["text"] and done["elements"][ref(done, "From")]["value"] == "Jaipur"
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "Quietly keep"), step(page, "Add to list"))           # nothing in its name: the page's own request is stopped
    assert done["steps_done"] == 0 and "Nothing was sent" in done["stopped"] and "added" not in done["text"] and site["posts"] == []
    with pytest.raises(ValueError, match="browser_act_confirmed"):
        steps(browser, done, step(done, "Send message"))


def test_steps_stop_when_the_page_moves_or_a_button_becomes_another_one(browser, site):
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "Find trains"), step(page, "Add to list"))
    assert done["steps_done"] == 1 and "another address" in done["stopped"] and "/search" in done["url"]
    page = open_page(browser, site)
    done = steps(browser, page, step(page, "Next"), step(page, "Next"))                           # the same button now says "Continue to seats"
    assert done["steps_done"] == 1 and "Next" in done["stopped"] and '{"wizard":1}' in done["text"]


def test_steps_follow_the_owners_mode_and_are_checked_before_anything_runs(browser, site):
    assert approval_mode("browser_steps") == "approve"
    page = open_page(browser, site)
    good = step(page, "Add to list")
    for wrong in ([], [good] * (MAX_STEPS + 1), [{"action": "click"}], [good, {**good, "observation_id": "x"}], [good, {**good, "value": 3}], "click"):
        with pytest.raises(ValueError):
            browser.call("browser_steps", {"observation_id": page["observation_id"], "steps": wrong})
    for mode, words in (("ask", "Ask first"), ("plan", "Plan only")):
        set_mode(mode)
        with pytest.raises(ValueError, match=words):
            steps(browser, page, good)
    set_mode("normal")
    assert "added" not in browser.observe()["text"]


def test_the_step_limit_also_counts_steps_in_one_call(browser, site):
    page = open_page(browser, site)
    limit, browser.options["max_actions"] = browser.options["max_actions"], browser.actions + 2
    try:
        done = steps(browser, page, *[step(page, "Add to list")] * 4)
    finally:
        browser.options["max_actions"] = limit
    assert done["steps_done"] == 2 and "used up" in done["stopped"] and '{"added":2}' in done["text"]


# ---- the page changed since the model looked

def test_a_redrawn_control_is_found_again_by_its_name(browser, site):
    page = open_page(browser, site)
    browser.engine.evaluate(browser.session, "document.querySelector('#redraw').click()")          # the site redraws itself, as Calendar does
    done = act(browser, page, "Tuesday")
    assert '{"day":1}' in done["text"]
    later = act(browser, done, "Reload days")
    assert ref(later, "Tuesday") != ref(page, "Tuesday")
    again = browser.call("browser_act", {"observation_id": later["observation_id"], "ref": ref(page, "Tuesday"), "action": "click"})      # a number from an older look
    assert '{"day":2}' in again["text"]


def test_two_steps_planned_on_one_look_both_run_but_the_same_step_never_runs_twice(browser, site):
    page = open_page(browser, site)
    act(browser, page, "Add to list")
    done = act(browser, page, "Tuesday")                                                            # planned on the same, now older, look
    assert '{"added":1,"day":1}' in done["text"]
    with pytest.raises(Exception, match="observe again") as caught:                                 # a call sent twice (a time-out, a retry)
        act(browser, page, "Add to list")
    assert '{"added":1,"day":1}' in caught.value.page["text"]


def test_an_old_look_at_another_address_is_not_acted_on(browser, site):
    page = open_page(browser, site)
    open_page(browser, site, "/other")
    with pytest.raises(Exception, match="observe again") as caught:
        act(browser, page, "Add to list")
    assert caught.value.page["url"].endswith("/other")


def test_a_control_the_owners_card_could_not_name_is_not_clicked(browser, site):
    page = open_page(browser, site)
    later = act(browser, page, "Reload days")
    with pytest.raises(ValueError, match=r"It is \[" + ref(later, "Tuesday") + r"\] there"):
        browser.call("browser_act_confirmed", {"observation_id": later["observation_id"], "ref": ref(page, "Tuesday"), "action": "click"})
    with pytest.raises(ValueError, match="not on the page any more"):
        browser.call("browser_act", {"observation_id": later["observation_id"], "ref": "9999", "action": "click"})
    assert "day" not in browser.observe()["text"].split("{")[-1]


def test_the_words_on_a_button_are_checked_even_when_its_number_is_old(browser, site):
    page = open_page(browser, site)
    other = {key: item for key, item in act(browser, page, "Add to list")["elements"].items()}
    browser.latest["observation"]["elements"] = {key: item for key, item in other.items() if item["name"] != "Send message"}             # a long page lists only part of it
    with pytest.raises(ValueError, match="not on the page any more"):
        browser.call("browser_act", {"observation_id": browser.latest["observation"]["observation_id"], "ref": ref(page, "Send message"), "action": "click"})
    assert site["posts"] == []


def test_a_box_the_site_replaces_when_it_is_clicked_is_still_filled(browser, site):
    page = open_page(browser, site, "/swap")
    done = act(browser, page, "Search all", "fill", "Amber Fort")
    assert done["elements"][ref(done, "Search all")]["value"] == "Amber Fort"
    with pytest.raises(ValueError, match="replaced that box"):                                       # never carries on in a box that turned secret
        act(browser, done, "Nickname", "fill", "Ravi the great")


def test_smaras_own_bar_never_takes_its_clicks_and_the_owner_can_still_press_stop(browser, site):
    page = open_page(browser, site, "/top")
    for count in range(1, 5):
        page = act(browser, page, "Search")
        assert page["title"] == f"pressed {count}"
    where = browser.engine.evaluate(browser.session, "(() => { const r = document.querySelector('#smara-agent-banner button').getBoundingClientRect();"
                                                      " return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    engine = browser.engine
    engine._call(engine.page(engine.sessions[browser.session]).mouse.click(*where))                  # the owner's own click on Stop
    with pytest.raises(ValueError, match="paused"):
        act(browser, page, "Search")
    assert browser.observe()["title"] == "pressed 4"


def test_a_timer_left_from_an_earlier_press_does_not_bring_stop_back_under_the_next_one(browser, site):
    act(browser, open_page(browser, site, "/top"), "Search")                    # the bar is drawn with the first step
    engine = browser.engine
    shown = lambda: browser.engine.evaluate(browser.session, "document.querySelector('#smara-agent-banner button').style.pointerEvents")
    page = engine.page(engine.sessions[browser.session])
    aside = lambda: engine._call(smara_bridge.banner_aside(page))
    aside(); time.sleep(1); aside(); time.sleep(.8)                 # 1.8 s after the first, 0.8 s after the second
    assert shown() == "none"                                        # 24 Dec: it was back, Smara pressed it and paused itself
    time.sleep(1)
    assert shown() == "auto"                                        # and the owner can press it again


# ---- a failed step

def test_a_failed_step_gives_the_page_so_the_next_one_can_go_on(browser, site):
    page = act(browser, open_page(browser, site), "Show banner")
    with pytest.raises(ValueError, match="in front of that control") as caught:
        act(browser, page, "Under")
    shown = caught.value.page                                                                       # 12 Dec: "use a ref from the page below", with no page below
    after = act(browser, shown, "Hide banner")
    assert act(browser, after, "Under")["title"] == "Trips"


def test_the_failure_and_the_page_reach_the_model(browser, site, monkeypatch, tmp_path):
    class Failing(NativeBrowser):
        def call(self, name, arguments):
            error = ValueError("could not click 4"); error.page = {"url": "https://x.test/", "elements": {"7": {}}}
            raise error
    monkeypatch.setattr("smara.native_browser.NativeBrowser", Failing)
    sent = [{"jsonrpc": "2.0", "id": 1, "method": "initialize"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "browser_act", "arguments": {}}}]
    out = io.StringIO()
    serve(tmp_path, [site["base"]], io.StringIO("".join(json.dumps(item) + "\n" for item in sent)), out)
    reply = json.loads(out.getvalue().splitlines()[1])["result"]
    assert reply["isError"] and "could not click 4" in reply["content"][0]["text"] and '"7"' in reply["content"][0]["text"]


# ---- tabs and windows that close

def test_a_popup_that_closes_itself_leaves_smara_on_the_page_behind_it(browser, site):
    popup = act(browser, open_page(browser, site), "Choose a station")
    assert popup["title"] == "Stations"
    back = act(browser, popup, "Jaipur Junction")
    assert back["title"] == "Trips" and "closed during the step" in back["note"]
    assert '{"added":1}' in act(browser, back, "Add to list")["text"]


def test_a_closed_window_is_said_plainly_and_the_next_open_works(browser, site):
    page = open_page(browser, site)
    engine = browser.engine
    engine._call(engine.page(engine.sessions[browser.session]).close())                              # the owner closes the window
    with pytest.raises(ValueError, match="window was closed.*browser_open"):
        act(browser, page, "Add to list")
    with pytest.raises(ValueError, match="window was closed"):
        browser.call("browser_tabs", {})
    again = open_page(browser, site)
    assert again["title"] == "Trips" and "new one" in again["note"]
    engine._call(engine.browser.close())                                                             # the whole browser is gone
    again = open_page(browser, site, "/other")
    assert again["url"].endswith("/other") and "note" in again
    assert "note" not in open_page(browser, site)


def test_closing_a_browser_that_is_already_gone_is_not_an_error(browser, site, tmp_path):
    other = NativeBrowser(tmp_path, [site["base"]])
    open_page(other, site)
    other.engine._call(other.engine.browser.close())
    assert other.call("browser_close", {})["closed"] is True


def test_a_chat_with_no_page_yet_says_to_open_one(browser, site, tmp_path):
    fresh = NativeBrowser(tmp_path, [site["base"]])
    assert fresh.call("browser_tabs", {})["tabs"] == []
    with pytest.raises(ValueError, match="No page is open.*browser_open"):
        fresh.call("browser_observe", {})


def test_signins_survive_a_closed_window_on_smaras_own_profile(site, tmp_path, monkeypatch, shared):
    set_mode("normal")
    monkeypatch.setenv("SMARA_BROWSER_PROFILE", str(tmp_path / "profile"))
    browser = NativeBrowser(tmp_path, [site["base"]])
    try:
        open_page(browser, site)
        browser.engine.evaluate(browser.session, "document.cookie='signed=yes; max-age=9999; path=/'")
        browser.call("browser_scroll", {"dy": 10})
        browser.engine._call(browser.engine.shared.close())                                          # the X on the window
        page = open_page(browser, site)
        assert page["title"] == "Trips" and "Sign-ins are kept" in page["note"]
        assert browser.engine.shared is not None and any(item["name"] == "signed" for item in browser.engine.cookies(browser.session))
    finally:
        browser.engine.shutdown()
