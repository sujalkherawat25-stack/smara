"""Routine browser steps run without asking; outward ones go through browser_act_confirmed; the owner's mode decides.

Real Chromium on a made-up shop page served from this test. Nothing leaves this PC.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from smara import agent_audit, native_views
from smara.native_browser import NativeBrowser, approval_mode, TOOLS
from smara.native_browser_control import current_mode, manage, mode_path, set_mode

SHOP = """<!doctype html><title>Corner Shop</title>
<h1>Corner Shop</h1>
<form method="get" action="/search"><input type="search" name="q" aria-label="Search the shop"><button type="submit">Find</button></form>
<a href="/about">About us</a> <a href="/account/exit">Sign out</a>
<button role="tab" onclick="document.querySelector('#panel').textContent='reviews shown'">Reviews</button><div id="panel">no reviews yet</div>
<label><input type="checkbox" id="gift"> Gift wrap</label> <label><input type="checkbox" id="mail"> Email me offers</label>
<select aria-label="Colour"><option>Red</option><option>Blue</option></select>
<input aria-label="Notes" id="notes"><textarea aria-label="Your message" id="message"></textarea>
<input type="password" aria-label="Your password"><input name="otp" aria-label="One-time code">
<input autocomplete="cc-number" aria-label="Card number"><input aria-label="PAN number"><input type="file" aria-label="Choose a file">
<form method="post" action="/contact"><input name="note" aria-label="Order note"><button type="submit">Save my note</button></form>
<button id="send" onclick="fetch('/api/send',{method:'POST',body:'hi'})">Send message</button>
<button id="quiet" onclick="fetch('/api/save',{method:'POST',body:'x'}).catch(()=>{document.querySelector('#panel').textContent='save failed'})">Quietly keep</button>
<button id="view" onclick="fetch('/api/view',{method:'POST',body:'{&quot;day&quot;:&quot;2026-12-14&quot;}'})">Refresh view</button>
<button id="sync" onclick="fetch('/api/state',{method:'POST',body:JSON.stringify({text:document.querySelector('#notes').value})})">Sync notes</button>
<button id="gone" onclick="fetch('/api/items/7',{method:'DELETE'})">Tidy</button>
<button id="bye" onclick="fetch('/api/session/delete-all',{method:'POST',body:'x'})">Clean up</button>
<button id="logit" onclick="fetch('/log/batch',{method:'POST',body:'x'})">Log view</button>
<button id="ping" onclick="navigator.sendBeacon('/track','x')">Show details</button>
"""


@pytest.fixture(scope="module")
def shop():
    posts = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_GET(self):
            path = urlsplit(self.path)
            body = SHOP if path.path == "/" else f"<!doctype html><title>{path.path}</title><p>page {path.path} {json.dumps(parse_qs(path.query))}</p>"
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(body.encode())
        def do_POST(self):
            posts.append(self.path); self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<!doctype html><title>sent</title><p>received</p>")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {"base": f"http://127.0.0.1:{server.server_port}", "posts": posts}
    server.shutdown(); server.server_close()


@pytest.fixture(scope="module")
def browser(shop, tmp_path_factory):
    """One real browser for the whole file (starting Chromium is the slow part); each test starts from the same clean state."""
    home = tmp_path_factory.mktemp("state")
    patch = pytest.MonkeyPatch()
    patch.setenv("SMARA_DESKTOP_STATE", str(home / "desktop.json"))
    patch.setenv("SMARA_AUDIT_DIR", str(home / "audit"))
    patch.setenv("SMARA_BRIDGE_HOME", str(home / "bridge"))
    patch.setattr("smara.native_browser._is_public_http_url", lambda url: url.startswith(shop["base"] + "/") or url == shop["base"])
    instance = NativeBrowser(home, [shop["base"]], {"max_actions": 500})
    instance.shop = shop
    yield instance
    instance.engine.shutdown()
    patch.undo()


@pytest.fixture(autouse=True)
def clean_start(request, shop):
    if "browser" not in request.fixturenames:
        yield
        return
    instance = request.getfixturevalue("browser")
    shop["posts"].clear()
    set_mode("normal")
    agent_audit.delete(None)
    instance.blocked_writes = []
    instance.typed = []
    instance.allow_writes = False
    yield


def open_shop(browser):
    return browser.call("browser_open", {"url": browser.shop["base"] + "/"})


def ref(page, label, role=None):
    return next(key for key, item in page["elements"].items() if item["name"] == label and (role is None or item["role"] == role))


def act(browser, page, label, action="click", value=None, tool="browser_act", role=None):
    arguments = {"observation_id": page["observation_id"], "ref": ref(page, label, role), "action": action}
    if value is not None:
        arguments["value"] = value
    return browser.call(tool, arguments)


def test_the_two_tools_and_who_asks_for_each():
    names = [entry["name"] for entry in TOOLS]
    assert "browser_act" in names and "browser_act_confirmed" in names
    assert approval_mode("browser_act") == "approve" and approval_mode("browser_act_confirmed") == "prompt"
    for name in ("browser_login", "browser_fill_code", "browser_upload", "browser_download"):
        assert approval_mode(name) == "prompt"
    assert approval_mode("browser_open") == "prompt"          # answered by the relay unless the address carries something (native_addresses)
    for name in ("browser_observe", "browser_scroll", "browser_close", "browser_handoff"):
        assert approval_mode(name) == "approve"
    shapes = {entry["name"]: entry["inputSchema"] for entry in TOOLS}
    assert shapes["browser_act"] == shapes["browser_act_confirmed"]
    assert "browser_act_confirmed" in next(entry for entry in TOOLS if entry["name"] == "browser_act")["description"]


def test_routine_steps_run_without_asking_and_nothing_is_sent(browser):
    page = open_shop(browser)
    act(browser, page, "Reviews")                                                         # a tab
    page = browser.observe()
    assert "reviews shown" in page["text"]
    page = act(browser, browser.observe(), "Email me offers", "check", role="checkbox")   # a tick box, even one that says "Email"
    page = act(browser, page, "Colour", "select", "Blue")                                 # a list
    page = act(browser, page, "Notes", "fill", "Ring the bell")                           # an ordinary text box
    page = act(browser, page, "Search the shop", "fill", "red scarf")                     # a plain GET search form
    page = act(browser, page, "Find", "click")
    assert "/search" in page["url"] and "red scarf" in page["text"]
    page = browser.call("browser_open", {"url": browser.shop["base"] + "/"})
    page = act(browser, page, "About us", "click")                                        # a link
    assert page["url"].endswith("/about")
    assert browser.shop["posts"] == []


def test_a_step_that_sends_is_refused_and_the_confirmed_tool_does_it(browser):
    page = open_shop(browser)
    for label, role in (("Send message", "button"), ("Sign out", "link")):
        with pytest.raises(ValueError, match="browser_act_confirmed"):
            act(browser, page, label, role=role)
    assert browser.shop["posts"] == []
    # a form that posts: the button's words are harmless, the form is what sends
    with pytest.raises(ValueError, match=r"form that sends what was entered to 127.0.0.1 \(POST\)"):
        act(browser, page, "Save my note")
    assert browser.shop["posts"] == []
    done = act(browser, page, "Save my note", tool="browser_act_confirmed")               # the owner said yes
    assert browser.shop["posts"] == ["/contact"] and done["title"] == "sent"
    assert not browser.allow_writes


def test_secret_card_file_and_line_break_steps_are_refused(browser):
    page = open_shop(browser)
    with pytest.raises(ValueError, match="browser_login"):
        act(browser, page, "Your password", "fill", "hunter2")
    with pytest.raises(ValueError, match="browser_fill_code"):
        act(browser, page, "One-time code", "fill", "123456")
    with pytest.raises(ValueError, match="never types into"):
        act(browser, page, "Card number", "fill", "4111 1111 1111 1111")
    with pytest.raises(ValueError, match="browser_act_confirmed"):
        act(browser, page, "Card number", "click")
    with pytest.raises(ValueError, match="PAN|Smara never types"):
        act(browser, page, "PAN number", "fill", "ABCDE1234F")
    with pytest.raises(ValueError, match="file chooser"):
        act(browser, page, "Choose a file", "click")
    with pytest.raises(ValueError, match="card number"):
        act(browser, page, "Notes", "fill", "4111 1111 1111 1111")                         # a card number in an ordinary box
    with pytest.raises(ValueError, match="line break"):
        act(browser, page, "Your message", "fill", "line one\nline two")
    # the confirmed tool still never drives a password or a file box
    for label in ("Your password", "Choose a file"):
        with pytest.raises(ValueError, match="browser_login|browser_upload"):
            act(browser, page, label, "fill", "x", tool="browser_act_confirmed")
    assert browser.shop["posts"] == []


def test_a_page_that_sends_on_its_own_is_stopped_and_told_to_use_the_confirmed_tool(browser):
    page = open_shop(browser)
    result = act(browser, page, "Quietly keep")                                           # a plain-looking button whose script posts
    assert browser.shop["posts"] == []
    assert result["stopped_before_sending"] is True
    assert "127.0.0.1" in result["message"] and "browser_act_confirmed" in result["message"] and "Nothing was sent" in result["message"]
    assert result["observation_id"] != page["observation_id"]                              # a fresh page to carry on from
    again = act(browser, open_shop(browser), "Quietly keep", tool="browser_act_confirmed")
    assert browser.shop["posts"] == ["/api/save"] and "stopped_before_sending" not in again


def test_a_beacon_is_dropped_without_a_question(browser):
    page = open_shop(browser)
    result = act(browser, page, "Show details")                                            # sendBeacon is a POST, stopped, not worth a question
    assert "stopped_before_sending" not in result and browser.shop["posts"] == []


def test_requests_the_page_makes_on_its_own_are_judged_by_what_they_carry(browser):
    class Request:
        def __init__(self, url, kind="fetch", method="POST", body=b"", headers=None):
            self.url, self.resource_type, self.method, self.post_data_buffer, self.headers = url, kind, method, body, headers or {}
    browser.page_site = "shop.test"
    judge = browser.judge_request
    assert judge(Request("https://stats.example.org/collect", "xhr")) == "drop"             # another site's analytics: never a question
    assert judge(Request("https://shop.test/api/heartbeat", "ping")) == "background"           # same site, nothing in it
    assert judge(Request("https://api.shop.test/x/log", "fetch")) == "drop"                  # plainly logging
    assert judge(Request("https://api.shop.test/rpc/read", "fetch", body=b'{"day":"today"}')) == "background"
    assert judge(Request("https://pay.example.org/charge", "document")) == "send"            # a form being submitted
    assert judge(Request("https://api.shop.test/items/7", "fetch", method="DELETE")) == "send"
    assert judge(Request("https://api.shop.test/cart/insert", "fetch")) == "send"            # the address names a changing action
    browser.typed = ["Team lunch"]
    assert judge(Request("https://api.shop.test/sync", "fetch", body=b'{"t":"team lunch"}')) == "send"                  # carries what was typed
    assert judge(Request("https://api.shop.test/sync", "fetch", body='{"t":"Team\\u0020lunch"}'.encode())) == "background"   # escapes we do not guess at
    assert judge(Request("https://api.shop.test/sync?x=Team%20lunch", "fetch")) == "send"
    assert judge(Request("https://api.shop.test/sync", "fetch", body=b"\x1f\x8b", headers={"Content-Encoding": "gzip"})) == "send"   # unreadable while typed
    browser.typed = []
    assert judge(Request("https://api.shop.test/sync", "fetch", body=b"\x1f\x8b", headers={"Content-Encoding": "gzip"})) == "background"


def test_a_click_whose_page_only_reads_or_logs_goes_through_without_a_question(browser):
    page = open_shop(browser)
    result = act(browser, page, "Refresh view")                                            # a POST read with nothing typed and no action word
    assert "stopped_before_sending" not in result and browser.shop["posts"] == ["/api/view"]
    browser.shop["posts"].clear()
    result = act(browser, open_shop(browser), "Log view")                                   # plainly logging: dropped, no question
    assert "stopped_before_sending" not in result and browser.shop["posts"] == []


def test_a_click_that_sends_typed_text_or_deletes_still_stops_whatever_it_is_called(browser):
    page = open_shop(browser)
    act(browser, page, "Notes", action="fill", value="Team lunch on Friday")
    result = act(browser, open_shop(browser), "Sync notes") if False else None
    page = browser.call("browser_observe", {})
    result = act(browser, page, "Sync notes")                                              # an innocent label, but it carries what was typed
    assert result["stopped_before_sending"] is True and browser.shop["posts"] == []
    browser.typed = []
    for label in ("Tidy", "Clean up"):                                                      # a DELETE; an address that says delete-all
        result = act(browser, browser.call("browser_observe", {}), label)
        assert result["stopped_before_sending"] is True and browser.shop["posts"] == []


def test_save_names_itself_and_discard_does_not(browser):
    from smara.native_browser_policy import critical_label
    assert critical_label("Save", {}) == "Save" and critical_label("Save changes", {}).lower() == "save"
    assert critical_label("Discard", {}) == "" and critical_label("Close without saving", {}) == ""
    assert critical_label("Format disk", {}).lower() == "format" and critical_label("Language & format", {}) == ""


def test_modes_are_read_on_every_step_and_can_change_in_the_middle_of_a_chat(browser):
    page = open_shop(browser)
    set_mode("ask")                                                                         # Ask first: every step goes through the card
    with pytest.raises(ValueError, match="Ask first"):
        act(browser, page, "Notes", "fill", "one")
    page = act(browser, page, "Notes", "fill", "one", tool="browser_act_confirmed")
    set_mode("plan")                                                                        # Plan only: nothing at all
    for tool in ("browser_act", "browser_act_confirmed"):
        with pytest.raises(ValueError, match="Look only"):
            act(browser, page, "Notes", "fill", "two", tool=tool)
    for name, extra in (("browser_upload", {"path": "a.txt"}), ("browser_download", {}), ("browser_fill_code", {"code": "1234"})):
        with pytest.raises(ValueError, match="Look only"):
            browser.call(name, {"observation_id": page["observation_id"], "ref": ref(page, "Notes"), **extra})
    assert browser.observe()["title"] == "Corner Shop"                                      # looking still works
    set_mode("normal")                                                                      # and back
    act(browser, browser.observe(), "Notes", "fill", "three")


def test_a_missing_or_broken_mode_file_means_every_step_asks(browser):
    page = open_shop(browser)
    mode_path().unlink()
    assert current_mode() == "ask"
    with pytest.raises(ValueError, match="Ask first"):
        act(browser, page, "Notes", "fill", "x")
    mode_path().write_text("not json", encoding="utf-8")
    assert current_mode() == "ask"
    mode_path().write_text(json.dumps({"mode": "anything"}), encoding="utf-8")
    assert current_mode() == "ask"


def test_every_step_is_in_the_activity_log_with_the_control_and_the_site(browser):
    page = open_shop(browser)
    page = act(browser, page, "Notes", "fill", "Ring the bell")
    with pytest.raises(ValueError):
        act(browser, page, "Send message")
    act(browser, page, "Save my note", tool="browser_act_confirmed")
    set_mode("plan")
    with pytest.raises(ValueError):
        act(browser, open_shop(browser), "Notes", "fill", "two")
    rows = [row for row in agent_audit.entries(limit=50) if row["kind"] == "browser"]
    done = next(row for row in rows if row["action"] == "browser_act" and row["detail"]["action"] == "fill" and row["outcome"] == "done")
    assert done["approval"] == "auto" and done["target"] == "127.0.0.1 · textbox “Notes”" and done["detail"]["host"] == "127.0.0.1"
    assert done["detail"]["label"] == "Notes" and done["detail"]["value"] == "Ring the bell" and done["detail"]["mode"] == "normal"
    refused = next(row for row in rows if row["detail"].get("refused") == "critical")
    assert refused["target"].startswith("127.0.0.1") and "Send message" in refused["target"] and "browser_act_confirmed" in refused["outcome"]
    asked = next(row for row in rows if row["action"] == "browser_act_confirmed" and row["outcome"] != "")
    assert asked["approval"] == "asked" and "Save my note" in asked["target"]
    planned = next(row for row in rows if "Look only" in row["outcome"])
    assert planned["detail"]["mode"] == "plan"


def test_a_typed_secret_is_never_written_to_the_log(browser):
    page = open_shop(browser)
    for label, value in (("Your password", "hunter2"), ("Notes", "4111 1111 1111 1111")):
        with pytest.raises(ValueError):
            act(browser, page, label, "fill", value)
    text = json.dumps(agent_audit.entries(limit=50))
    assert "hunter2" not in text and "4111 1111 1111 1111" not in text


def test_the_runtime_hook_does_not_repeat_the_steps_the_browser_logs_itself(browser, tmp_path):
    hook = agent_audit.RuntimeAuditor(task="t1")
    def completed(tool, arguments):
        return {"method": "item/completed", "params": {"threadId": "t1", "item": {"type": "mcpToolCall", "server": "smara_browser", "tool": tool,
                                                                                  "arguments": arguments, "status": "completed", "durationMs": 5}}}
    hook.from_runtime(completed("browser_act", {"ref": "3"}))
    hook.from_runtime(completed("browser_act_confirmed", {"ref": "3"}))
    assert agent_audit.entries(limit=10) == []
    hook.from_runtime(completed("browser_open", {"url": "https://shop.test/"}))              # every other browser step is still recorded
    assert [row["action"] for row in agent_audit.entries(limit=10)] == ["browser_open"]


def test_the_approval_card_names_the_control_and_the_site(browser):
    page = open_shop(browser)
    card = lambda tool, **a: native_views.describe("smara_browser", tool, {"observation_id": page["observation_id"], **a})
    assert card("browser_act_confirmed", ref=ref(page, "Send message"), action="click") == "Click the “Send message” button on 127.0.0.1 (“Corner Shop”)."
    assert card("browser_act_confirmed", ref=ref(page, "Notes"), action="fill", value="Hi").startswith("Type “Hi” into the “Notes” box on 127.0.0.1")


def test_the_app_can_set_and_read_the_mode_without_a_project(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    assert manage({"operation": "browser_control", "action": "mode"}) == {"mode": "ask"}              # nothing saved yet
    assert manage({"operation": "browser_control", "action": "mode", "mode": "plan"}) == {"mode": "plan"}
    assert manage({"operation": "browser_control", "action": "mode"}) == {"mode": "plan"}
    for bad in ({"mode": "everything"}, {"mode": "normal", "workspace": "C:/x"}):
        with pytest.raises(ValueError):
            manage({"operation": "browser_control", "action": "mode", **bad})
    assert current_mode() == "plan"


def test_the_mode_request_works_through_the_same_entry_the_app_uses(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys
    from pathlib import Path
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PYTHONIOENCODING": "utf-8"}
    def ask(request):
        done = subprocess.run([sys.executable, "-m", "smara.native_management", "--native-manage"], input=json.dumps(request), text=True,
                              capture_output=True, timeout=120, env=env)
        return json.loads(done.stdout)
    assert ask({"operation": "browser_control", "action": "mode", "mode": "plan"}) == {"result": {"mode": "plan"}}
    assert current_mode() == "plan"                                     # the helper reads what the app's request saved
    assert "error" in ask({"operation": "browser_control", "action": "mode", "mode": "everything"})
    assert current_mode() == "plan"


def test_an_approval_is_worded_in_plain_words_even_when_the_page_is_gone(tmp_path, monkeypatch):
    from smara import native_goals, native_hosted, native_views
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    params = {"serverName": "smara_browser", "message": 'Allow the smara_browser MCP server to run tool "browser_act_confirmed"?',
              "_meta": {"tool_params": {"observation_id": "obs_gone0000000000000000", "ref": "16", "action": "click"}}}
    card = native_hosted.describe_tool(params)
    assert "control number 16" in card and "MCP server" not in card and "browser_act_confirmed" not in card
    native_views.save("obs_seen0000000000000000", {"url": "https://calendar.example.org/r", "title": "Calendar", "elements": {"3": ["button", "Save"]}})
    params["_meta"]["tool_params"] = {"observation_id": "obs_seen0000000000000000", "ref": "3", "action": "click"}
    stored = native_goals.GoalStore._plain({"method": "mcpServer/elicitation/request", "params": params})   # written when the step asks
    assert "“Save” button on calendar.example.org" in stored["_meta"]["smara_summary"]
    (tmp_path / "approval-views" / "obs_seen0000000000000000.json").unlink()                              # pruned later: the stored words remain
    assert "“Save” button on calendar.example.org" in native_hosted.describe_tool(stored)
    assert native_goals.GoalStore._plain({"method": "item/commandExecution/requestApproval", "params": {"command": "dir"}}) == {"command": "dir"}


def test_the_drive_picker_is_not_taken_for_a_sign_in_frame():
    from smara import smara_bridge as bridge
    picker = {"type": "", "ac": "", "name": "close picker", "label": "", "frame": "https://docs.google.com/picker?authuser=0&origin=x", "framed": True}
    assert bridge.secret_field(picker) is False
    assert bridge.secret_field({**picker, "frame": "https://accounts.google.com/signin/v2"}) is True
    assert bridge.secret_field({**picker, "frame": "https://shop.example/auth/login"}) is True


def test_full_auto_sends_with_no_card_but_a_delete_the_page_makes_still_asks(browser):
    # 31 Dec 2026, the owner's choice: Full auto asks for nothing except money, passwords and codes, and deleting.
    from smara import native_full_auto
    from smara.native_ask_policy import auto_answer
    set_mode("full")
    page = open_shop(browser)
    act(browser, page, "Send message")                                                    # "send": goes ahead with its POST
    for _ in range(40):
        if browser.shop["posts"]: break
        __import__("time").sleep(.05)
    assert browser.shop["posts"] == ["/api/send"]
    act(browser, open_shop(browser), "Save my note")                                      # a form that posts: goes ahead too
    assert "/contact" in browser.shop["posts"]
    for label in ("Tidy", "Clean up"):                                                    # unnamed deletes: stopped, and the card asks
        out = act(browser, open_shop(browser), label)
        assert out["stopped_before_sending"] and "always asked" in out["message"]
        card = {"id": 3, "method": "mcpServer/elicitation/request",
                "params": {"threadId": "t", "serverName": "smara_browser", "mode": "form", "requestedSchema": {"type": "object", "properties": {}},
                           "_meta": {"codex_approval_kind": "mcp_tool_call",
                                     "tool_params": {"observation_id": out["observation_id"], "ref": ref(out, label), "action": "click"}}}}
        assert auto_answer(card, "full", None, skips=native_full_auto.skips()) is None
    assert not any(path.startswith("/api/session") for path in browser.shop["posts"])
    with pytest.raises(ValueError, match="password"):
        act(browser, open_shop(browser), "Your password", "fill", "x")                     # passwords are never typed
    assert not browser.allow_writes
