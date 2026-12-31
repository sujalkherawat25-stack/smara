"""Policy tests with a fake backend. Real Windows input is covered by scripts run manually (see docs/computer-use-design.md)."""
import http.server
import threading
import time
import pytest
from smara import native_computer as nc
from smara.native_computer import Computer, grant_path, luhn_card_like, redact
from smara.native_profiles import write_object
from smara.native_windows import parse_chord


def element(index, kind, name, rect=(0, 0, 100, 20), **extra):
    return {"index": index, "type": kind, "name": name, "automation_id": "", "enabled": True, "password": False, "sensitive": False,
            "rect": list(rect), "rel": list(rect), "depth": 0, **extra}


class Fake:
    def __init__(self):
        self.calls, self.elements = [], [element(0, "Edit", "Customer name", (0, 0, 100, 20)), element(1, "Button", "Send invoice", (0, 30, 100, 50)),
                                          element(2, "Button", "Apply", (0, 60, 100, 80)), element(3, "Edit", "Password", (0, 90, 100, 110), password=True, sensitive=True)]
        self.focus = None; self.title = "Fixture"; self.window = {"id": "7", "app": "fixture.exe", "title": "Fixture", "pid": 1, "created": 1.0, "exe": "fixture.exe", "handle": 7}

    def targets(self): return [dict(self.window, foreground=True, minimized=False)]
    def rect(self, _): return [0, 0, 400, 300]
    def observe(self, target, identity, screenshot=True, text=True):
        self.calls.append(("observe", identity))
        return {"elements": [dict(e) for e in self.elements], "focused": self.focus, "image": b"PNG" if screenshot else None, "capture": "window",
                "fingerprint": repr(self.calls[-1:]) + str(len(self.calls)), "rect": list(self.rect(None)), "title": self.title, "foreground": True, "truncated": False}
    def focused(self, _): return self.focus
    def click(self, target, x, y, button="left", count=1): self.calls.append(("click", x, y, button, count))
    def click_element(self, target, oid, index, rect, **kw): self.calls.append(("click_element", index, kw))
    def type_text(self, target, text, permitted=lambda: True, check_focus=None):
        if check_focus: check_focus()
        self.calls.append(("type", text))
    def focus_element(self, target, oid, index): self.calls.append(("focus", index))
    def press_key(self, target, chord): self.calls.append(("key", chord))
    def scroll(self, target, x, y, dx, dy): self.calls.append(("scroll", x, y, dx, dy))
    def drag(self, target, *a): self.calls.append(("drag", a))
    def set_value(self, target, oid, index, value): self.calls.append(("set_value", index, value))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(nc.time, "sleep", lambda _: None)
    grant = {"id": "g", "enabled": True, "scope": "desktop", "target": {}, "actions": 0, "expires": time.time() + 900}
    write_object(grant_path(tmp_path), grant)
    backend = Fake()
    return Computer(tmp_path, backend), backend, grant, tmp_path


def act(computer, args, confirmed=False):
    obs = computer.observe("7") if computer.latest is None else {"observation_id": computer.latest["observation_id"]}
    return computer.call("computer_act_confirmed" if confirmed else "computer_act", {"observation_id": obs["observation_id"], **args})


def test_observe_gives_numbered_tree_screenshot_and_hides_secret_fields(setup):
    computer, _, _, tmp = setup
    out = computer.call("computer_observe", {"window_id": "7"})
    assert "[0] Edit \"Customer name\"" in out["tree"] and "secret field" in out["tree"] and out["uploaded"] is False
    assert (tmp / ".smara/computer" / (out["observation_id"] + ".png")).read_bytes() == b"PNG"


def test_routine_actions_run_without_confirmation_and_return_fresh_observation(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")
    result = computer.call("computer_act", {"observation_id": first["observation_id"], "action": "click", "element_index": 0})
    assert result["observation_id"] != first["observation_id"] and ("click_element", 0, {"button": "left", "count": 1}) in backend.calls
    computer.call("computer_act", {"observation_id": result["observation_id"], "action": "type_text", "text": "Sharma"})
    assert ("type", "Sharma") in backend.calls


def test_critical_actions_need_the_confirmed_tool(setup):
    computer, backend, _, _ = setup
    for args in ({"action": "click", "element_index": 1}, {"action": "click", "x": 50, "y": 40}, {"action": "press_key", "key": "Alt+F4"}):
        with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, args)
    assert not [c for c in backend.calls if c[0] in {"click", "click_element", "key"}]
    act(computer, {"action": "click", "element_index": 1}, confirmed=True)
    assert [c[0] for c in backend.calls if c[0] != "observe"] == ["click_element"]
    assert nc.approval_mode("computer_act") == "approve" and nc.approval_mode("computer_act_confirmed") == "prompt" and nc.approval_mode("excel_save") == "prompt"


def test_tally_accept_shortcuts_are_critical(setup):
    computer, backend, _, _ = setup
    backend.window["app"] = "tally.exe"; backend.elements.append(element(4, "Text", "Accept ? Yes or No"))
    with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "press_key", "key": "Control+a"})
    with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "press_key", "key": "Return"})
    act(computer, {"action": "press_key", "key": "Down"})


def test_secrets_are_never_typed_even_when_confirmed(setup):
    computer, backend, _, _ = setup
    backend.focus = {"type": "Edit", "name": "Password", "sensitive": True, "password": True}
    for confirmed in (False, True):
        with pytest.raises(ValueError, match="Refused"): act(computer, {"action": "type_text", "text": "hunter2"}, confirmed)
    backend.focus = {"type": "Edit", "name": "Customer name", "sensitive": False}; computer.latest = None
    with pytest.raises(ValueError, match="card number"): act(computer, {"action": "type_text", "text": "4111 1111 1111 1111"})
    with pytest.raises(ValueError, match="Secret fields"): act(computer, {"action": "set_value", "element_index": 3, "value": "x"})
    assert not [c for c in backend.calls if c[0] in {"type", "set_value"}]
    act(computer, {"action": "type_text", "text": "Invoice 4111"})  # Not Luhn-valid


def test_focus_changing_to_a_secret_field_stops_typing(setup):
    computer, backend, _, _ = setup
    computer.observe("7")
    backend.focus = {"type": "Edit", "name": "One-time password", "sensitive": True}
    with pytest.raises(ValueError, match="Refused"): computer.call("computer_act", {"observation_id": computer.latest["observation_id"], "action": "type_text", "text": "x"})


def test_observation_is_spent_by_every_action_and_never_blindly_replayed(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")
    args = {"observation_id": first["observation_id"], "action": "press_key", "key": "Tab"}
    computer.call("computer_act", args)
    with pytest.raises(ValueError, match="Stale"): computer.call("computer_act", args)
    assert len([c for c in backend.calls if c[0] == "key"]) == 1


def test_uncertain_failure_consumes_observation_and_allowance(setup):
    computer, backend, _, tmp = setup
    def boom(*a, **k): raise OSError("SendInput blocked")
    backend.press_key = boom
    first = computer.observe("7")
    args = {"observation_id": first["observation_id"], "action": "press_key", "key": "Tab"}
    with pytest.raises(OSError): computer.call("computer_act", args)
    with pytest.raises(ValueError, match="Stale"): computer.call("computer_act", args)
    from smara.native_computer import selected
    assert selected(tmp)["actions"] == 1


def test_stop_expiry_and_allowance_block_everything(setup):
    computer, backend, grant, tmp = setup
    first = computer.observe("7")
    write_object(grant_path(tmp), {**grant, "actions": nc.ACTION_LIMIT})
    with pytest.raises(ValueError, match="allowance"): computer.call("computer_act", {"observation_id": first["observation_id"], "action": "press_key", "key": "Tab"})
    write_object(grant_path(tmp), {"enabled": False})
    for name, args in (("computer_windows", {}), ("computer_observe", {"window_id": "7"}), ("tally_read", {"report": "status"}), ("excel_live", {"action": "list"})):
        with pytest.raises(ValueError, match="stopped or expired"): computer.call(name, args)
    write_object(grant_path(tmp), {**grant, "expires": time.time() - 1})
    with pytest.raises(ValueError, match="expired"): computer.call("computer_windows", {})


def test_window_scope_grant_hides_other_apps(setup):
    computer, backend, grant, tmp = setup
    write_object(grant_path(tmp), {**grant, "scope": "window", "target": {"pid": 99, "created": 1.0}})
    assert computer.call("computer_windows", {})["windows"] == []
    with pytest.raises(ValueError, match="Unknown window"): computer.observe("7")


def test_window_moved_or_closed_is_rejected_before_input(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")
    backend.rect = lambda _: [5, 5, 405, 305]
    with pytest.raises(ValueError, match="a point on it is not safe to use"): computer.call("computer_act", {"observation_id": first["observation_id"], "action": "click", "x": 1, "y": 1})
    assert not backend.calls[1:] or backend.calls[-1][0] == "observe"


def test_malformed_action_arguments_rejected(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")["observation_id"]
    for bad in ({"action": "click"}, {"action": "click", "element_index": 0, "x": 1, "y": 2}, {"action": "type_text", "text": "a", "x": 1}, {"action": "fly"},
                {"action": "press_key", "key": "Win+r"}, {"action": "press_key", "key": "Meta+r"}, {"action": "type_text", "text": "a\x07"}, {"action": "click", "element_index": 99}):
        with pytest.raises(ValueError): computer.call("computer_act", {"observation_id": first, **bad})
        computer.latest["created"] = time.monotonic()
    assert [c for c in backend.calls if c[0] != "observe"] == []


def test_chord_parser():
    assert parse_chord("Control_L+Shift+a") == ([0x11, 0x10], ord("A"))
    assert parse_chord("Return") == ([], 0x0D) and parse_chord("F2")[1] == 0x71 and parse_chord("KP_5")[1] == 0x65 and parse_chord("ctrl+plus")[1] == 0xBB
    for bad in ("Win+r", "Super", "a+b", "Control+", "Bogus"):
        with pytest.raises(ValueError): parse_chord(bad)


def test_card_detection_and_redaction():
    assert luhn_card_like("pay 4111-1111-1111-1111 now") and not luhn_card_like("Invoice 1234567890123")
    assert "GOCSPX" not in redact("client idGOCSPX-SyntheticFixtureValue000000") and "[redacted-secret]" in redact("password: hunter22")
    assert redact("Ledger: Sundry Debtors 1,250.00") == "Ledger: Sundry Debtors 1,250.00"


def test_mcp_tool_list_has_distinct_approval_classes():
    names = {t["name"]: nc.approval_mode(t["name"]) for t in nc.TOOLS}
    assert names["computer_act"] == "approve" and names["computer_act_confirmed"] == "prompt" and names["tally_read"] == "approve"


# ---- Tally read path against a fake local server -------------------------------------------------
TALLY_XML = (b'<?xml version="1.0"?><ENVELOPE><BODY><DATA><COLLECTION>'
             b'<LEDGER NAME="Cash"><NAME>Cash</NAME><PARENT>Cash-in-Hand</PARENT><CLOSINGBALANCE>-1250.00</CLOSINGBALANCE></LEDGER>'
             b'<LEDGER NAME="Sharma &amp; Co"><NAME>Sharma &amp; Co</NAME><PARENT>Sundry Debtors</PARENT><CLOSINGBALANCE>&#4; 500.00</CLOSINGBALANCE></LEDGER>'
             b'</COLLECTION></DATA></BODY></ENVELOPE>')


@pytest.fixture
def tally_server():
    seen = []
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
            self.send_response(200); self.send_header("Content-Length", str(len(TALLY_XML))); self.end_headers(); self.wfile.write(TALLY_XML)
        def log_message(self, *a): pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], seen
    server.shutdown()


def test_tally_read_parses_tally_xml_and_only_sends_export_requests(setup, tally_server):
    port, seen = tally_server
    computer = setup[0]
    out = computer.call("tally_read", {"report": "ledgers", "company": "Demo & Co", "port": port})
    assert out["read_only"] and out["row_count"] == 2 and out["rows"][1]["NAME"] == "Sharma & Co" and out["rows"][1]["CLOSINGBALANCE"] == "500.00"
    assert "<TALLYREQUEST>Export</TALLYREQUEST>" in seen[0] and "Demo &amp; Co" in seen[0] and "Import" not in seen[0]
    computer.call("tally_read", {"report": "vouchers", "voucher_type": 'Sales"', "from_date": "20250401", "to_date": "20260331", "port": port})
    assert "<SVFROMDATE>20250401</SVFROMDATE>" in seen[1] and '= "Sales"</SYSTEM>' in seen[1]
    with pytest.raises(ValueError, match="YYYYMMDD"): computer.call("tally_read", {"report": "vouchers", "from_date": "1-4-2025", "port": port})
    with pytest.raises(ValueError, match="Invalid"): computer.call("tally_read", {"report": "ledgers", "host": "evil"})


def test_tally_unreachable_is_a_clear_error(setup):
    with pytest.raises(ValueError, match="not reachable"): setup[0].call("tally_read", {"report": "status", "port": 1})


def test_open_url_opens_the_default_browser_and_returns_its_window(setup, monkeypatch):
    computer, backend, _, _ = setup
    opened = []
    backend.open_url = lambda url, executable=None: opened.append(url)
    brave = {"id": "9", "app": "brave.exe", "title": "TechCrunch", "pid": 2, "created": 2.0, "exe": "brave.exe", "handle": 9}
    monkeypatch.setattr(backend, "targets", lambda: [dict(backend.window, foreground=False, minimized=False), dict(brave, foreground=True, minimized=False)])
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: url.startswith("https://techcrunch.com"))
    out = computer.call("computer_open_url", {"url": "https://techcrunch.com/category/artificial-intelligence/"})
    assert opened == ["https://techcrunch.com/category/artificial-intelligence/"]
    assert [w["app"] for w in out["windows"]] == ["brave.exe"] and out["windows"][0]["foreground"] is True
    # The returned window can be observed straight away with the normal tools.
    assert computer.call("computer_observe", {"window_id": "9"})["window"]["id"] == "9"


@pytest.mark.parametrize("url", ["http://127.0.0.1:9000/", "file:///C:/Users/x/secret.txt", "https://user:pw@example.com/", "javascript:alert(1)", "x" * 2500])
def test_open_url_refuses_private_local_and_credentialed_addresses(setup, url):
    computer, backend, _, _ = setup
    backend.open_url = lambda _url, _exe=None: pytest.fail("Must not reach the browser")
    with pytest.raises(ValueError, match="public http"):
        computer.call("computer_open_url", {"url": url})


def test_open_url_in_the_owners_own_browser_uses_that_browser(setup, monkeypatch):
    computer, backend, grant, root = setup
    opened = []
    backend.open_url = lambda url, executable=None: opened.append((url, executable))
    brave = {"id": "9", "app": "brave.exe", "title": "LinkedIn", "pid": 2, "created": 2.0, "exe": "brave.exe", "handle": 9}
    monkeypatch.setattr(backend, "targets", lambda: [dict(brave, foreground=True, minimized=False)])
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: url.startswith("https://www.linkedin.com"))
    monkeypatch.setattr("smara.smara_bridge.find_browser", lambda name: r"C:\Braverave.exe" if name == "brave" else None)
    out = computer.call("computer_open_url", {"url": "https://www.linkedin.com/messaging/", "browser": "brave"})
    assert opened == [("https://www.linkedin.com/messaging/", r"C:\Braverave.exe")] and out["windows"][0]["app"] == "brave.exe"
    with pytest.raises(ValueError, match="not installed"):
        computer.call("computer_open_url", {"url": "https://www.linkedin.com/", "browser": "chrome"})
    write_object(grant_path(root), {**grant, "scope": "apps", "apps": ["excel.exe"]})     # access to Excel only: Brave is just opened
    out = computer.call("computer_open_url", {"url": "https://www.linkedin.com/", "browser": "brave"})
    assert opened[-1] == ("https://www.linkedin.com/", opened[0][1]) and "windows" not in out
    assert "computer_request_access" in out["detail"]


def test_opening_a_page_needs_no_access_but_looking_at_it_does(tmp_path, monkeypatch):
    """30 Dec 2026: "open my Instagram page in my Brave" cost an access card, a refused open and a second card for the same page."""
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    backend, opened = Fake(), []
    backend.open_url = lambda url, executable=None: opened.append((url, executable))
    backend.targets = lambda: pytest.fail("No window may be read without access")
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: url.startswith("https://www.instagram.com"))
    monkeypatch.setattr("smara.smara_bridge.find_browser", lambda name: r"C:\Brave\brave.exe" if name == "brave" else None)
    computer = Computer(tmp_path, backend)
    out = computer.call("computer_open_url", {"url": "https://www.instagram.com/smara/", "browser": "brave"})
    assert opened == [("https://www.instagram.com/smara/", r"C:\Brave\brave.exe")] and out["opened"] == "https://www.instagram.com/smara/"
    assert "windows" not in out and "computer_request_access" in out["detail"]
    computer.call("computer_open_url", {"url": "https://www.instagram.com/"})                       # the owner's default browser
    assert opened[-1] == ("https://www.instagram.com/", None)
    with pytest.raises(ValueError, match="computer_request_access.*ask the owner in this chat") as refusal:
        computer.call("computer_windows", {})                                                        # looking still needs the owner's OK
    assert "Settings >" not in str(refusal.value) and "Allow my apps" not in str(refusal.value)
    nc.control.pause("bar")                                                                           # paused: nothing opens
    with pytest.raises(ValueError, match="(?i)paused"):
        computer.call("computer_open_url", {"url": "https://www.instagram.com/"})
    assert len(opened) == 2


def test_look_only_refuses_every_click_and_says_the_owner_did_not_refuse(setup, monkeypatch):
    computer, backend, _, _ = setup
    monkeypatch.setattr(nc, "owner_mode", lambda: "plan")
    seen = computer.call("computer_observe", {"window_id": "7"})                     # looking works
    for name, args in [("computer_act", {"observation_id": seen["observation_id"], "action": "click", "element_index": 1}),
                       ("computer_act_confirmed", {"observation_id": seen["observation_id"], "action": "click", "element_index": 1}),
                       ("computer_steps", {"observation_id": seen["observation_id"], "steps": [{"action": "click", "element_index": 1}]}),
                       ("excel_save", {}), ("excel_live", {"action": "write", "range": "A1", "values": [["1"]]})]:
        with pytest.raises(ValueError, match="Look only.*did not refuse.*Auto"):
            computer.call(name, args)
    assert not any(call[0].startswith("click") for call in backend.calls)
    monkeypatch.setattr(nc, "owner_mode", lambda: "normal")
    assert act(computer, {"action": "click", "element_index": 1}, confirmed=True)["observation_id"]


def test_asking_for_access_in_chat_starts_a_limited_grant_for_those_apps(tmp_path, monkeypatch):
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    computer = Computer(tmp_path, Fake())
    assert nc.approval_mode("computer_request_access") == "prompt"          # the owner taps Allow on a card first
    out = computer.call("computer_request_access", {"apps": ["Chrome", "tally"], "minutes": 45, "reason": "Check LinkedIn"})
    assert out["granted"] is True and out["minutes"] == 45 and "Chrome" in out["apps"] and "TallyPrime" in out["apps"]
    grant = nc.selected(tmp_path)
    assert grant["scope"] == "apps" and "chrome.exe" in grant["apps"] and "tallyprime.exe" in grant["apps"]
    assert 44 * 60 < grant["expires"] - time.time() <= 45 * 60
    assert computer.grant()["id"] == grant["id"]                              # tools work at once, no restart


def test_access_requests_are_bounded_and_refuse_odd_input(tmp_path, monkeypatch):
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    computer = Computer(tmp_path, Fake())
    assert computer.call("computer_request_access", {"minutes": 9999})["minutes"] == 120
    assert computer.call("computer_request_access", {"minutes": 1})["minutes"] == 5
    for bad in ({"apps": "chrome"}, {"minutes": "30"}, {"shell": "cmd"}, {"apps": ["a"] * 13}):
        with pytest.raises(ValueError):
            computer.call("computer_request_access", bad)


def test_an_app_name_that_is_not_understood_is_ignored_not_fatal(tmp_path, monkeypatch):
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    computer = Computer(tmp_path, Fake())
    out = computer.call("computer_request_access", {"apps": ["Windows windows", "Chrome"]})
    assert out["granted"] is True and out["ignored_app_names"] == ["Windows windows"] and "Chrome" in out["apps"]
    assert "chrome.exe" in nc.selected(tmp_path)["apps"]


def test_access_is_never_given_to_other_apps_than_the_ones_asked_for(tmp_path, monkeypatch):
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    computer = Computer(tmp_path, Fake())
    with pytest.raises(ValueError, match="No access was given"):          # used to open Excel, Tally and Notepad instead
        computer.call("computer_request_access", {"apps": ["Smara Desktop app"]})
    assert nc.selected(tmp_path) is None
    assert computer.call("computer_request_access", {"apps": ["smara", "Telegram"]})["apps"] == ["Telegram"]
    computer.call("computer_request_access", {"apps": ["WhatsApp"]})
    assert nc.selected(tmp_path)["apps"] == ["whatsapp.exe", "whatsapp.root.exe"]


def test_opening_an_app_that_is_already_open_returns_its_window(setup, monkeypatch):
    import smara.native_windows as windows
    computer, backend, _, _ = setup
    monkeypatch.setattr(windows, "resolve_launch", lambda name: "shell:AppsFolder\\\\Notes!App")
    monkeypatch.setattr(backend, "launch", lambda path: None, raising=False)
    backend.window = dict(backend.window, app="telegram.exe", exe="telegram.exe")
    ticks = iter(range(0, 1000, 2))
    monkeypatch.setattr(nc.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(nc.time, "sleep", lambda s: None)
    out = computer.call("computer_launch", {"app": "telegram"})
    assert [w["app"] for w in out["windows"]] == ["telegram.exe"], out


def test_keys_that_leave_the_app_for_windows_are_refused():
    for chord in ("Control+Escape", "ctrl+shift+esc", "Alt+Escape", "Alt+Tab", "alt+shift+tab"):
        with pytest.raises(ValueError, match="leaves the app"):
            parse_chord(chord)
    assert parse_chord("Escape")[1] == 0x1B and parse_chord("Shift+Tab") == ([0x10], 0x09) and parse_chord("ctrl+Tab")[1] == 0x09


def test_browser_windows_are_observed_again_until_the_page_appears(setup):
    computer, backend, _, _ = setup
    backend.window = dict(backend.window, app="brave.exe", exe="brave.exe")
    page = element(1, "Document", "TechCrunch")
    chrome_only = [element(0, "Button", "Back")]
    real_observe, looks = backend.observe, []
    def observe(target, identity, screenshot=True, text=True):
        raw = real_observe(target, identity, screenshot, text)
        raw["elements"] = chrome_only + ([page] if len(looks) >= 2 else [])  # Chromium shows the page from the third look
        looks.append(identity)
        return raw
    backend.observe = observe
    out = computer.call("computer_observe", {"window_id": "7"})
    assert len(looks) == 3 and out["page_ready"] is True and "Document" in out["tree"] and "note" not in out
    # The observation the agent acts on is the last one, so its ids stay valid for the click.
    assert out["observation_id"] == looks[-1]


def test_browser_page_that_never_appears_is_reported_not_guessed(setup):
    computer, backend, _, _ = setup
    backend.window = dict(backend.window, app="chrome.exe", exe="chrome.exe")
    real_observe = backend.observe
    def observe(target, identity, screenshot=True, text=True):
        raw = real_observe(target, identity, screenshot, text); raw["elements"] = [element(0, "Button", "Back")]; return raw
    backend.observe = observe
    out = computer.call("computer_observe", {"window_id": "7"})
    assert out["page_ready"] is False and "do not click blind" in out["note"]


def test_non_browser_windows_are_not_delayed(setup):
    computer, backend, _, _ = setup
    looks = []
    real_observe = backend.observe
    backend.observe = lambda *a, **k: (looks.append(1), real_observe(*a, **k))[1]
    out = computer.call("computer_observe", {"window_id": "7"})
    assert len(looks) == 1 and "page_ready" not in out


def test_type_text_into_a_named_field_clicks_it_first(setup):
    computer, backend, _, _ = setup
    act(computer, {"action": "type_text", "element_index": 0, "text": "Mohita Shadwani"})
    assert [c for c in backend.calls if c[0] != "observe"] == [("click_element", 0, {"button": "left", "count": 1}), ("type", "Mohita Shadwani")]
    backend.calls.clear()
    act(computer, {"action": "type_text", "x": 10, "y": 5, "text": "hi"})
    assert [c for c in backend.calls if c[0] != "observe"] == [("click", 10, 5, "left", 1), ("type", "hi")]
    with pytest.raises(ValueError, match="never written"): act(computer, {"action": "type_text", "element_index": 3, "text": "abc"})
    computer.latest = None
    with pytest.raises(ValueError, match="both x and y"): act(computer, {"action": "type_text", "x": 10, "text": "hi"})
    act(computer, {"action": "press_key", "key": "Tab", "element_index": 0})           # the keyboard goes to that field first
    assert [c for c in backend.calls if c[0] != "observe"][-2:] == [("focus", 0), ("key", "Tab")]


def test_a_refused_call_repeated_word_for_word_is_stopped(monkeypatch, capsys, tmp_path):
    import io, json, sys
    class Stub:
        workspace, holder, label = tmp_path, "h", "test"
        def __init__(self, *_): self.n = 0
        def call(self, name, args):
            self.n += 1
            raise ValueError("Unexpected arguments for type_text")
    stub = Stub()
    monkeypatch.setattr(nc, "Computer", lambda *_: stub)
    monkeypatch.setattr(nc, "audit_call", lambda *a, **k: None)
    bad = {"name": "computer_act", "arguments": {"action": "type_text", "bogus": 1, "observation_id": "o", "text": "x"}}
    other = {"name": "computer_act", "arguments": {"action": "type_text", "observation_id": "o", "text": "y"}}
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize"}] + [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": p}
                                                                       for i, p in enumerate([bad, bad, bad, other], 1)]
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n".join(json.dumps(x) for x in lines) + "\n"))
    nc.main(["--workspace", str(tmp_path)])
    texts = [json.loads(l)["result"]["content"][0]["text"] for l in capsys.readouterr().out.splitlines()[1:]]
    assert texts[0].startswith("Computer call rejected") and "already sent this exact call 1 time" in texts[1] and "2 time" in texts[2]
    assert texts[3].startswith("Computer call rejected") and stub.n == 2      # repeats never reach the computer; a changed call does
def owners_brave(backend, address_name="Address and search bar"):
    """The owner's Brave on a YouTube video: address bar above the page, a search box inside the page."""
    backend.window = dict(backend.window, app="brave.exe", exe="brave.exe", title="Lofi beats - YouTube")
    backend.title = "Lofi beats - YouTube - Brave"
    address = element(0, "Edit", address_name, (80, 10, 900, 40), value="youtube.com/watch?v=abc")
    backend.elements = [address, element(1, "Document", "Lofi beats - YouTube", (0, 50, 1000, 700)),
                        element(2, "Edit", "Search", (300, 60, 700, 90)), element(3, "Button", "Back", (0, 10, 30, 40))]
    return address, backend.elements[2]


@pytest.mark.parametrize("confirmed", [False, True])
def test_a_refused_private_url_is_not_typed_into_the_address_bar_instead(setup, confirmed):
    computer, backend, _, _ = setup
    owners_brave(backend)
    with pytest.raises(ValueError, match="computer_open_url refuses this address.*not done another way"):
        act(computer, {"action": "set_value", "element_index": 0, "value": "http://127.0.0.1:8765/form.html"}, confirmed)
    computer.latest = None
    with pytest.raises(ValueError, match="computer_open_url refuses this address"):
        act(computer, {"action": "set_value", "element_index": 0, "value": "192.168.1.5/admin"}, confirmed)
    assert not [c for c in backend.calls if c[0] != "observe"]


def test_the_address_bar_of_the_owners_tab_is_never_typed_into(setup):
    computer, backend, _, _ = setup
    address, _ = owners_brave(backend)
    backend.focus = dict(address)
    for args in ({"action": "type_text", "text": "lofi beats playlist"}, {"action": "type_text", "text": "http://localhost:3000"},
                 {"action": "press_key", "key": "Return"}, {"action": "press_key", "key": "Control+v"}, {"action": "press_key", "key": "a"}):
        for confirmed in (False, True):
            computer.latest = None
            with pytest.raises(ValueError, match="address bar|computer_open_url refuses"): act(computer, args, confirmed)
    computer.latest = None
    with pytest.raises(ValueError, match=r"Open the page with computer_open_url, then observe"):
        act(computer, {"action": "type_text", "text": "lofi beats playlist"})
    assert not [c for c in backend.calls if c[0] != "observe"]
    computer.latest = None
    act(computer, {"action": "press_key", "key": "Escape"})                 # leaving the bar is fine
    assert ("key", "Escape") in backend.calls


def test_an_unnamed_or_translated_address_bar_is_found_by_where_it_sits(setup):
    computer, backend, _, _ = setup
    address, _ = owners_brave(backend, address_name="पता और खोज बार")
    with pytest.raises(ValueError, match="address bar"):
        act(computer, {"action": "set_value", "element_index": 0, "value": "https://www.youtube.com/"})
    assert not [c for c in backend.calls if c[0] != "observe"]


def test_text_fields_inside_the_page_are_still_typed_into(setup):
    computer, backend, _, _ = setup
    _, search = owners_brave(backend)
    act(computer, {"action": "set_value", "element_index": 2, "value": "http://127.0.0.1:8765/form.html"})
    backend.focus = dict(search)
    computer.latest = None
    act(computer, {"action": "type_text", "text": "lofi beats"})
    assert ("set_value", 2, "http://127.0.0.1:8765/form.html") in backend.calls and ("type", "lofi beats") in backend.calls


def test_focus_jumping_to_the_address_bar_mid_typing_is_refused(setup):
    computer, backend, _, _ = setup
    address, search = owners_brave(backend)
    backend.focus = dict(search)
    obs = computer.observe("7")
    backend.focused = lambda _: dict(address)
    with pytest.raises(ValueError, match="address bar"):
        computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "type_text", "text": "lofi beats"})
    assert not [c for c in backend.calls if c[0] == "type"]


def test_address_bar_rule_is_for_browsers_only_and_is_in_the_tool_text_and_prompt(setup):
    computer, backend, _, _ = setup
    backend.elements = [element(0, "Edit", "Address bar", (0, 0, 100, 20))]     # e.g. File Explorer-like app, not a browser
    act(computer, {"action": "set_value", "element_index": 0, "value": "Kolkata office"})
    assert ("set_value", 0, "Kolkata office") in backend.calls
    from smara.native_prompt import BASE_PROMPT
    described = {t["name"]: t["description"] for t in nc.TOOLS}
    assert "never type in the address bar" in described["computer_act"] and "computer_open_url" in described["computer_act"]
    assert "Open pages only with `computer_open_url` (it reuses the job's tab)" in BASE_PROMPT and len(BASE_PROMPT) < 6800


def test_type_text_aimed_at_the_address_bar_by_index_or_point_is_refused(setup):
    computer, backend, _, _ = setup
    _, search = owners_brave(backend)
    backend.focus = dict(search)                    # focus is in the page, but the call aims at the address bar
    for target in ({"element_index": 0}, {"x": 500, "y": 25}):
        computer.latest = None
        with pytest.raises(ValueError, match="computer_open_url refuses this address"):
            act(computer, {"action": "type_text", "text": "127.0.0.1:8765/form.html", **target}, True)
    assert not [c for c in backend.calls if c[0] != "observe"]


def test_the_act_tool_text_tells_the_model_how_to_type():
    described = {t["name"]: t["description"] for t in nc.TOOLS}["computer_act"]
    assert "type_text with just the text" in described and "element_index" in described and "Document" in described
    assert "ONE call" in nc._ACT_PROPS["text"]["description"] and "one at a time" in nc._ACT_PROPS["text"]["description"]


# ---- short answers: only what changed is written out -----------------------------------------------------

def page(count):
    return [element(i, "Button" if i % 2 else "Text", f"Item {i}", (0, i * 20, 100, i * 20 + 18)) for i in range(count)]


def test_act_answer_lists_only_changed_elements_and_keeps_the_other_indexes(setup):
    computer, backend, _, _ = setup
    backend.elements = page(40)
    first = computer.observe("7")
    assert first["tree_mode"] == "full" and "[39]" in first["tree"]
    backend.elements = page(40)
    backend.elements[5] = element(5, "Button", "Item 5 changed", (0, 100, 100, 118))
    out = act(computer, {"action": "scroll", "x": 5, "y": 5, "scroll_y": 3})
    assert out["tree_mode"] == "changes" and out["unchanged"] == 39 and "Item 5 changed" in out["tree"] and "Item 6" not in out["tree"]
    assert len(out["tree"]) < len(first["tree"]) / 10
    assert out["effect"]["changed_ui_text"] is True and out["observation_id"] == computer.latest["observation_id"]


def test_an_inserted_row_does_not_renumber_the_elements_after_it(setup):
    computer, backend, _, _ = setup
    backend.elements = page(30)
    computer.observe("7")
    # A new first row pushes everything down by one position and backend numbers; the rows keep their own numbers.
    shifted = [element(0, "Button", "Banner", (0, 0, 100, 18))] + [element(i + 1, e["type"], e["name"], (0, e["rect"][1], 100, e["rect"][3]), depth=0) for i, e in enumerate(page(30))]
    backend.elements = shifted
    out = act(computer, {"action": "scroll", "x": 5, "y": 5, "scroll_y": 3})
    by_name = {e["name"]: e for e in computer.latest["elements"]}
    assert out["tree_mode"] == "changes" and "Banner" in out["tree"] and "Item 9" not in out["tree"]
    assert by_name["Item 9"]["index"] == 9 and by_name["Item 9"]["raw"] == 10 and by_name["Banner"]["index"] >= 30
    # Clicking the unchanged element by its stable number reaches the backend's own number for it.
    act(computer, {"action": "click", "element_index": 9})
    assert ("click_element", 10, {"button": "left", "count": 1}) in backend.calls


def test_removed_elements_are_reported_as_gone_and_cannot_be_targeted(setup):
    computer, backend, _, _ = setup
    backend.elements = page(30)
    computer.observe("7")
    backend.elements = [e for e in page(30) if e["index"] not in {10, 11, 12}]
    out = act(computer, {"action": "scroll", "x": 5, "y": 5, "scroll_y": 3})
    assert out["tree_mode"] == "changes" and out["gone"] == "10-12"
    with pytest.raises(ValueError, match="Unknown element index"): act(computer, {"action": "click", "element_index": 11})


def test_mostly_new_page_and_observe_return_the_whole_tree(setup):
    computer, backend, _, _ = setup
    backend.elements = page(30)
    computer.observe("7")
    backend.elements = [element(i, "Button", f"Other {i}", (0, i * 20, 100, i * 20 + 18)) for i in range(30)]
    out = act(computer, {"action": "scroll", "x": 5, "y": 5, "scroll_y": 3})
    assert out["tree_mode"] == "full" and "Other 29" in out["tree"]
    assert computer.call("computer_observe", {"window_id": "7"})["tree_mode"] == "full"


def test_whole_tree_is_sent_again_after_a_run_of_short_answers(setup):
    computer, backend, _, _ = setup
    backend.elements = page(30)
    modes = [act(computer, {"action": "scroll", "x": 5, "y": 5, "scroll_y": 1})["tree_mode"] for _ in range(nc.MAX_DELTA_RUN + 2)]
    assert modes[:nc.MAX_DELTA_RUN] == ["changes"] * nc.MAX_DELTA_RUN and modes[nc.MAX_DELTA_RUN] == "full" and modes[-1] == "changes"


def test_decorations_are_hidden_from_the_model_but_the_policy_still_sees_them(setup):
    computer, backend, _, _ = setup
    backend.elements = [element(0, "Image", "Logo"), element(1, "Separator", ""), element(2, "Text", ""), element(3, "Button", "Send invoice"), element(4, "Text", "Total 100")]
    out = computer.observe("7")
    assert "Logo" not in out["tree"] and "Separator" not in out["tree"] and "[3] Button" in out["tree"] and "Total 100" in out["tree"]
    assert "@" in out["tree"].split("[3]")[1].split("\n")[0] and "@" not in out["tree"].split("[4]")[1]   # clickable elements keep their place
    assert len(computer.latest["elements"]) == 5
    with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "click", "element_index": 3})


def test_stale_observation_is_still_refused_after_a_short_answer(setup):
    computer, backend, _, _ = setup
    backend.elements = page(30)
    first = computer.observe("7")
    second = computer.call("computer_act", {"observation_id": first["observation_id"], "action": "scroll", "x": 5, "y": 5, "scroll_y": 1})
    assert second["tree_mode"] == "changes" or second["tree_mode"] == "full"
    with pytest.raises(ValueError, match="Stale observation"): computer.call("computer_act", {"observation_id": first["observation_id"], "action": "scroll", "x": 5, "y": 5, "scroll_y": 1})


def test_access_covers_only_the_apps_on_the_card(tmp_path, monkeypatch):
    # Seen 2 Dec 2026: a card that asked for Brave granted Excel, Tally, File Explorer, Notepad and Calculator as well.
    import smara.native_windows as windows
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(windows, "WindowsBackend", lambda: Fake())
    computer = Computer(tmp_path, Fake())
    out = computer.call("computer_request_access", {"apps": ["brave"], "reason": "Post the reel"})
    assert out["apps"] == ["Brave"] and nc.selected(tmp_path)["apps"] == ["brave.exe"]
    assert "excel.exe" not in nc.selected(tmp_path)["apps"]


def test_scrolling_at_an_index_that_is_not_there_says_so(setup):
    computer, _, _, _ = setup
    with pytest.raises(ValueError, match="Element 99 is not in the latest observation"):
        act(computer, {"action": "scroll", "element_index": 99, "scroll_y": 3})


def test_an_everyday_app_starts_without_a_grant_but_cannot_be_worked_in(tmp_path, monkeypatch):
    """Opening Notepad needs no card (docs/ASK_POLICY.md); looking at or clicking in it still needs the owner's grant."""
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(nc.time, "sleep", lambda _: None)
    backend = Fake()
    started, windows = [], [dict(backend.window, foreground=True, minimized=False)]
    backend.targets = lambda: list(windows)
    def launch(path):
        started.append(path)
        windows.append({"id": "9", "app": "notepad.exe", "title": "Untitled - Notepad", "pid": 2, "created": 2.0, "exe": "notepad.exe", "handle": 9})
    backend.launch = launch
    computer = Computer(tmp_path, backend)
    result = computer.call("computer_launch", {"app": "notepad"})
    assert result["launched"] == "notepad" and started and started[0].lower().endswith("notepad.exe")
    assert result["windows"] == [{"id": "9", "app": "notepad.exe", "title": "Untitled - Notepad"}]
    with pytest.raises(ValueError, match="computer_request_access"):
        computer.call("computer_windows", {})
    with pytest.raises(ValueError, match="computer_request_access"):
        computer.call("computer_observe", {"window_id": "9"})
    with pytest.raises(ValueError):
        computer.call("computer_launch", {"app": "..\\evil"})          # still only the fixed set of apps


# ---- the failed screen steps of 16-18 Dec 2026 ----------------------------------------------------------

def did(backend): return [c for c in backend.calls if c[0] != "observe"]


def test_a_message_box_longer_than_the_page_is_not_the_address_bar(setup):
    """A LinkedIn post box and a contact form's box run on below the visible page, so their rectangle is not inside it."""
    computer, backend, _, _ = setup
    address, _ = owners_brave(backend)
    box = element(4, "Edit", "Text editor for creating content", (300, 100, 700, 3000), in_page=True)
    backend.elements = [dict(address, in_page=False), *backend.elements[1:], box]
    backend.focus = dict(box)
    act(computer, {"action": "press_key", "key": "Control+a"})
    act(computer, {"action": "type_text", "element_index": 4, "text": "Hello"})
    act(computer, {"action": "set_value", "element_index": 4, "value": "Hello"})
    assert ("key", "Control+a") in did(backend) and ("type", "Hello") in did(backend)
    # What Windows says about the parents decides, also against the model: an address bar with any name, anywhere, is refused.
    backend.elements[0] = element(0, "Edit", "", (300, 100, 700, 130), in_page=False)
    backend.focus = dict(backend.elements[0]); computer.latest = None
    with pytest.raises(ValueError, match="address bar"): act(computer, {"action": "press_key", "key": "Return"})


def test_keys_that_land_in_the_address_bar_are_refused_even_when_the_step_names_a_page_field(setup):
    computer, backend, _, _ = setup
    address, _ = owners_brave(backend)
    backend.focus = dict(address)           # the click did not move the keyboard
    with pytest.raises(ValueError, match="address bar"): act(computer, {"action": "type_text", "element_index": 2, "text": "lofi"})
    assert not [c for c in backend.calls if c[0] == "type"]


@pytest.mark.parametrize("kind,name,asks", [
    ("Button", "Start a post", False), ("Button", "New post", False), ("Hyperlink", "View post", False), ("Button", "Share your thoughts...", False),
    ("Button", "Share to...", False), ("Button", "New message", False),
    ("ListItem", "Don't tap through five apps. Just text. Message Smara and share it with your whole team today", False),
    ("Button", "Post", True), ("Button", "Share", True), ("Button", "Share Post", True), ("Hyperlink", "Post", True), ("Button", "Send", True),
    ("Button", "Post now", True), ("Button", "Send message", True), ("Button", "Delete post", True), ("Button", "Publish your post", True),
    ("Button", "I have read everything on this page and I agree to pay the full amount for this order now", True),
    ("ListItem", "Delete this conversation and every message in it for all the people who are in the group", True),
    ("Button", "भेजें", True), ("Button", "अभी भुगतान करें", True), ("Button", "पोस्ट करें", True), ("Button", "खोजें", False)])
def test_only_controls_that_really_send_or_change_something_ask(setup, kind, name, asks):
    computer, backend, _, _ = setup
    backend.elements = [element(0, kind, name, (0, 0, 100, 20))]
    if asks:
        with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "click", "element_index": 0})
        assert not did(backend)
    else:
        act(computer, {"action": "click", "element_index": 0})
        assert did(backend)


def test_enter_in_a_chat_box_asks_but_not_in_a_search_box(setup):
    computer, backend, _, _ = setup
    for name, asks in (("Type a message", True), ("Add a comment…", True), ("Message Rahul", True), ("Message Body", False), ("Search", False), ("Message text", False)):
        backend.elements = [element(0, "Edit", name)]; backend.focus = dict(backend.elements[0]); backend.calls.clear()
        for args in ({"action": "press_key", "key": "Return"}, {"action": "press_key", "key": "Return", "element_index": 0}, {"action": "type_text", "text": "hi\n"}):
            computer.latest = None
            if asks:
                with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, args)
            else: act(computer, args)
        assert bool(did(backend)) is not asks


def test_a_key_is_judged_by_where_the_keyboard_is_now(setup):
    computer, backend, _, _ = setup
    obs = computer.observe("7")
    backend.focus = element(1, "Button", "Send invoice")          # the focus moved after the model looked
    with pytest.raises(ValueError, match="computer_act_confirmed"):
        computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "press_key", "key": "Return"})
    backend.focus = element(3, "Edit", "Password", sensitive=True)
    computer.latest = None; obs = computer.observe("7"); backend.sent = 0
    with pytest.raises(ValueError, match="Refused"): computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "press_key", "key": "a"})
    assert not did(backend)


def test_an_old_look_is_renewed_when_the_control_is_still_there(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")
    computer.latest["created"] -= nc.OBSERVATION_TTL + 5          # the model took minutes to answer
    backend.elements = [element(0, "Text", "New banner", (0, 0, 100, 8))] + [dict(e, index=e["index"] + 1, rel=[0, e["rel"][1] + 10, 100, e["rel"][3] + 10]) for e in backend.elements]
    out = computer.call("computer_act", {"observation_id": first["observation_id"], "action": "click", "element_index": 2})       # "Apply"
    assert did(backend)[0][:2] == ("click_element", 3)            # the same button, at its new place
    assert "New banner" in out["tree"]                            # and the model is told everything that changed since its own look


def test_an_old_look_is_not_renewed_when_anything_is_unclear(setup):
    computer, backend, _, _ = setup
    def late(args, change, confirmed=False):
        computer.latest = None; backend.title = "Fixture"; backend.elements = Fake().elements
        obs = computer.observe("7"); computer.latest["created"] -= nc.OBSERVATION_TTL + 5; change()
        return computer.call("computer_act_confirmed" if confirmed else "computer_act", {"observation_id": obs["observation_id"], **args})
    def gone(): backend.elements = backend.elements[:2]
    def twice(): backend.elements = backend.elements + [element(9, "Button", "Apply", (0, 200, 100, 220))]
    def another(): backend.title = "Another customer"
    for change in (gone, twice):
        with pytest.raises(ValueError, match="no longer clearly there"): late({"action": "click", "element_index": 2}, change)
    with pytest.raises(ValueError, match="not safe to use"): late({"action": "click", "x": 5, "y": 65}, lambda: None)
    with pytest.raises(ValueError, match="approved step was not run"): late({"action": "click", "element_index": 1}, another, confirmed=True)
    with pytest.raises(ValueError, match="keyboard is somewhere else"): late({"action": "type_text", "text": "x"}, lambda: None)
    assert not did(backend)
    late({"action": "click", "element_index": 1}, lambda: None, confirmed=True)      # still the same: the approved step runs
    assert did(backend)[0][:2] == ("click_element", 1)


def test_a_failure_before_anything_was_sent_keeps_the_look(setup):
    from smara.native_windows import ElementStale, ForegroundRequired
    computer, backend, _, _ = setup
    backend.sent = 0
    real = backend.click_element
    def covered(*a, **k): raise ForegroundRequired("That point is covered by “Clock” (clock.exe)")
    backend.click_element = covered
    obs = computer.observe("7")
    with pytest.raises(ValueError, match="covered by “Clock”.*Nothing was sent"):
        computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "click", "element_index": 2})
    backend.click_element = real
    computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "click", "element_index": 0})      # no "Stale observation"
    tries = []
    def once(*a, **k):
        tries.append(1)
        if len(tries) == 1: raise ElementStale("Element is gone; re-observe")
        return real(*a, **k)
    backend.click_element = once
    act(computer, {"action": "click", "element_index": 2})           # looked again and clicked the same button
    assert len(tries) == 2 and did(backend)[-1][1] == 2
    def half(*a, **k): backend.sent += 1; raise ElementStale("gone after the press")
    backend.click_element = half
    obs = {"observation_id": computer.latest["observation_id"]}
    with pytest.raises(ValueError, match="Outcome may be partial"): computer.call("computer_act", {**obs, "action": "click", "element_index": 2})
    with pytest.raises(ValueError, match="Stale"): computer.call("computer_act", {**obs, "action": "click", "element_index": 2})


# ---- several steps in one call --------------------------------------------------------------------------

def run(computer, *steps):
    obs = computer.observe("7")
    return computer.call("computer_steps", {"observation_id": obs["observation_id"], "steps": list(steps)})


def test_several_steps_run_in_order_and_find_a_box_whose_text_changed(setup):
    computer, backend, _, _ = setup
    typed = backend.type_text
    def type_text(target, text, *a, **k):
        typed(target, text, *a, **k); backend.elements[0] = dict(backend.elements[0], value=text)
    backend.type_text = type_text
    out = run(computer, {"action": "type_text", "element_index": 0, "text": "Sharma"}, {"action": "press_key", "key": "End", "element_index": 0},
              {"action": "click", "element_index": 2})
    assert out["steps_done"] == out["steps_asked"] == 3 and "stopped" not in out
    assert [c[0] for c in did(backend)] == ["click_element", "type", "focus", "key", "click_element"]
    assert 'value="Sharma"' in out["tree"] and out["tree_mode"] == "changes"       # a change made by an early step is not lost
    assert out["screenshot"]


def test_steps_stop_at_the_first_one_that_needs_the_owner(setup):
    computer, backend, _, _ = setup
    out = run(computer, {"action": "click", "element_index": 2}, {"action": "click", "element_index": 1}, {"action": "click", "element_index": 0})
    assert out["steps_done"] == 1 and "computer_act_confirmed" in out["stopped"] and len(did(backend)) == 1
    act(computer, {"action": "click", "element_index": 1}, confirmed=True)        # the answer carries a look the approval can use
    backend.calls.clear()
    with pytest.raises(ValueError, match="computer_act_confirmed"): run(computer, {"action": "click", "element_index": 1}, {"action": "click", "element_index": 2})
    with pytest.raises(ValueError, match="never written|Refused"): run(computer, {"action": "set_value", "element_index": 3, "value": "hunter2"})
    assert not did(backend)


def test_steps_are_bounded_and_checked_before_the_first_one_runs(setup):
    computer, backend, _, _ = setup
    ok = {"action": "click", "element_index": 2}
    for steps, why in (([], "1 to"), ([ok] * 9, "1 to"), ([ok, {"action": "click", "x": 5, "y": 5}], "Only the first step"),
                       ([ok, {"action": "type_text"}], "Missing arguments"), ([ok, {**ok, "observation_id": "x"}], "1 to"), ([ok, {"action": "computer_act_confirmed"}], "Unsupported")):
        with pytest.raises(ValueError, match=why): run(computer, *steps)
    assert not did(backend)
    with pytest.raises(ValueError, match="Stale"): computer.call("computer_steps", {"observation_id": "old", "steps": [ok]})


def test_steps_stop_when_a_window_opens_or_the_owner_presses_stop(setup):
    computer, backend, _, _ = setup
    windows = [dict(backend.window, foreground=True, minimized=False)]
    backend.targets = lambda: list(windows)
    real = backend.click_element
    def opens(*a, **k): real(*a, **k); windows.append({**windows[0], "id": "8", "title": "Choose a file"})
    backend.click_element = opens
    out = run(computer, {"action": "click", "element_index": 2}, {"action": "click", "element_index": 0})
    assert out["steps_done"] == 1 and "window opened" in out["stopped"] and out["new_windows"][0]["id"] == "8"
    backend.calls.clear()
    def stops(*a, **k): real(*a, **k); nc.control.stop("test")
    backend.click_element = stops
    out = run(computer, {"action": "click", "element_index": 2}, {"action": "click", "element_index": 0})
    assert len(did(backend)) == 1


# ---- the owner's hand on the mouse ----------------------------------------------------------------------

def test_the_owners_hand_on_the_mouse_comes_first(setup):
    computer, backend, _, _ = setup
    waits = [True, False]
    backend.wait_for_owner = lambda: waits.pop(0) if waits else False
    obs = computer.observe("7")
    computer.call("computer_act_confirmed", {"observation_id": obs["observation_id"], "action": "click", "x": 5, "y": 5})     # their hand only left the Allow button
    assert len(did(backend)) == 1
    waits[:] = [True]; obs = computer.observe("7")
    backend.elements = backend.elements[1:]                       # they changed the screen: a bare point is not trusted
    with pytest.raises(ValueError, match="not safe to use"):
        computer.call("computer_act", {"observation_id": obs["observation_id"], "action": "click", "x": 5, "y": 5})
    act(computer, {"action": "click", "element_index": 2})
    assert len(did(backend)) == 2


def _brave_job(setup, monkeypatch):
    computer, backend, _, _ = setup
    opened, tab = [], {"title": "Zepto - Brave"}
    backend.open_url = lambda url, executable=None: opened.append(url)
    brave = {"id": "9", "app": "brave.exe", "pid": 2, "created": 2.0, "exe": "brave.exe", "handle": 9}
    monkeypatch.setattr(backend, "targets", lambda: [dict(brave, title=tab["title"], foreground=True, minimized=False)])
    real_key = backend.press_key
    def press_key(target, chord):
        real_key(target, chord)
        if chord == "Control+l": backend.focus = tab.get("ctrl_l", {"type": "Edit", "name": "Address and search bar", "in_page": False})
        if chord == "Return": tab["title"] = tab.get("next_title", "Search results - Brave")       # the page in the tab changes
    backend.press_key = press_key
    monkeypatch.setattr("smara.research._is_public_http_url", lambda url: url.startswith("https://www.zepto.com"))
    return computer, backend, opened, tab


def test_the_next_page_of_a_job_goes_into_the_tab_it_opened_not_a_new_one(setup, monkeypatch):
    computer, backend, opened, tab = _brave_job(setup, monkeypatch)
    computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=chips"})
    backend.title = tab["title"]
    computer.call("computer_observe", {"window_id": "9"})                       # the job looks at its tab
    before = len(backend.calls)
    out = computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=biscuits"})
    assert opened == ["https://www.zepto.com/search?query=chips"] and out["same_tab"] is True    # no second tab
    assert backend.calls[before:] == [("key", "Control+l"), ("type", "https://www.zepto.com/search?query=biscuits"), ("key", "Return")]
    assert out["windows"][0]["title"] == "Search results - Brave"


def test_a_new_tab_is_opened_when_the_owner_has_moved_to_another_tab(setup, monkeypatch):
    computer, backend, opened, tab = _brave_job(setup, monkeypatch)
    computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=chips"})
    backend.title = tab["title"]
    computer.call("computer_observe", {"window_id": "9"})
    tab["title"] = "Owner's mail - Brave"                                        # the owner switched tabs
    out = computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=biscuits"})
    assert len(opened) == 2 and "same_tab" not in out
    assert not [c for c in backend.calls if c == ("key", "Control+l")]          # never types into the owner's tab


def test_the_address_is_typed_only_into_the_address_bar_never_into_the_page(setup, monkeypatch):
    computer, backend, opened, tab = _brave_job(setup, monkeypatch)
    computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=chips"})
    backend.title = tab["title"]
    computer.call("computer_observe", {"window_id": "9"})
    tab["ctrl_l"] = {"type": "Edit", "name": "Search input", "in_page": True}   # Ctrl+L left the keyboard in the site's own search box
    out = computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=biscuits"})
    assert not [c for c in backend.calls if c[0] == "type"] and ("key", "Return") not in backend.calls
    assert len(opened) == 2 and "same_tab" not in out                          # a new tab instead


def test_a_site_whose_title_never_changes_is_not_waited_on(setup, monkeypatch):
    computer, backend, opened, tab = _brave_job(setup, monkeypatch)
    computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=chips"})
    backend.title = tab["title"]
    computer.call("computer_observe", {"window_id": "9"})
    tab["next_title"] = tab["title"]                                             # "Instagram" on every page
    naps = []
    monkeypatch.setattr(nc.time, "sleep", naps.append)
    out = computer.call("computer_open_url", {"url": "https://www.zepto.com/search?query=biscuits"})
    assert out["same_tab"] is True and sum(naps) <= 2.5                          # was 8 seconds


def test_a_scroll_with_no_place_scrolls_the_middle_of_the_page(setup):
    computer, backend, _, _ = setup
    backend.elements = backend.elements + [element(9, "Document", "Feed", (0, 40, 400, 300))]
    act(computer, {"action": "scroll", "scroll_y": 600})
    assert ("scroll", 200, 170, 0, 600) in backend.calls
    backend.elements = backend.elements[:-1]; computer.latest = None
    act(computer, {"action": "scroll", "scroll_y": 300, "to_x": 5, "to_y": 9})   # to_x/to_y mean nothing to a scroll
    assert ("scroll", 200, 150, 0, 300) in backend.calls


def test_replace_clears_a_search_box_before_typing(setup, monkeypatch):
    computer, backend, _, _ = setup
    backend.window = {**backend.window, "app": "brave.exe"}
    backend.elements = [element(0, "Edit", "Search for products", in_page=True)]
    backend.focus = {"index": 0, "type": "Document", "name": "Zepto"}           # some sites keep focus on the page while the box takes keys
    act(computer, {"action": "type_text", "text": "Whisper Large", "element_index": 0, "replace": True})
    keys = [c for c in backend.calls if c[0] in {"key", "type"}]
    assert keys == [("key", "Control+a"), ("type", "Whisper Large")]


def test_replace_never_wipes_a_document_in_an_editor(setup):
    computer, backend, _, _ = setup
    backend.window = {**backend.window, "app": "notepad.exe"}
    with pytest.raises(ValueError, match="one-line box"):
        act(computer, {"action": "type_text", "text": "x", "element_index": 0, "replace": True})
    assert ("key", "Control+a") not in backend.calls
    backend.window = {**backend.window, "app": "fixture.exe"}                   # a named one-line box in another app is fine
    act(computer, {"action": "type_text", "text": "Sharma", "element_index": 0, "replace": True})
    assert ("key", "Control+a") in backend.calls and ("type", "Sharma") in backend.calls
    with pytest.raises(ValueError, match="true or false"):
        act(computer, {"action": "type_text", "text": "x", "replace": "yes"})
