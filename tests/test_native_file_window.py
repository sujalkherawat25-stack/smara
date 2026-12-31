"""The browser's own "choose a file" window, and approval cards that say what is being allowed.

Found in the owner's Desktop chats on 1 Dec 2026 (LinkedIn and Instagram posts in their own Brave):
- typing a file's path into that window was refused 16 times as "the browser's address bar", so Smara copied files into
  other folders and the owner had to say "do it yourself";
- pressing Open there sent a file to the website without asking;
- the one card shown read only "Allow the smara_computer MCP server to run tool computer_act_confirmed?".
The element list below follows the window Smara actually saw."""
import json

import pytest

from smara import native_computer as nc
from smara import native_views
from smara.native_hosted import describe_tool
from test_native_computer import act, element, setup  # noqa: F401

PHOTO = r"C:\Users\owner\pictures\shop-logo.png"


def file_window(backend, word="open", title="www.instagram.com wants to open"):
    backend.window = dict(backend.window, app="brave.exe", exe="brave.exe", title=title, **{"class": "#32770"})
    backend.title = title
    button = word.capitalize()
    backend.elements = [element(0, "Text", "File name:", (150, 505, 220, 525)), element(1, "ComboBox", "File name:", (230, 501, 680, 530)),
                        element(3, "SplitButton", button, (695, 537, 805, 570)), element(4, "Button", "Cancel", (820, 537, 930, 570)),
                        element(10, "Edit", "File name:", (234, 505, 656, 525)), element(11, "Button", "Open", (660, 502, 679, 529)),
                        element(56, "Edit", "Search Box", (692, 60, 890, 80)), element(62, "Edit", "Name", (233, 185, 338, 206), value="Earlier"),
                        element(99, "ListItem", "holiday.jpg", (214, 216, 540, 240))]
    return backend.elements


def sent(backend):
    return [c for c in backend.calls if c[0] != "observe"]


def test_a_files_path_can_be_typed_into_the_file_window(setup):
    computer, backend, _, _ = setup
    file_window(backend)
    seen = computer.call("computer_observe", {"window_id": "7"})
    assert seen["file_window"] == "open" and "computer_act_confirmed" in seen["file_window_help"]
    act(computer, {"action": "type_text", "element_index": 10, "text": PHOTO})
    assert ("type", PHOTO) in backend.calls
    computer.latest = None
    act(computer, {"action": "set_value", "element_index": 10, "value": "shop-logo.png"})
    assert ("set_value", 10, "shop-logo.png") in backend.calls


@pytest.mark.parametrize("address", ["http://127.0.0.1:8765/a.png", "https://example.com/a.png", "file:///C:/a.png",
                                     r"\\server\share\a.png", r'"\\10.0.0.1\x\a.png"', "//server/share/a.png"])
def test_the_file_window_never_takes_a_web_address_or_a_network_path(setup, address):
    computer, backend, _, _ = setup
    file_window(backend)
    for confirmed in (False, True):
        computer.latest = None
        with pytest.raises(ValueError, match="never typed into a file window"):
            act(computer, {"action": "type_text", "element_index": 10, "text": address}, confirmed)
    assert not sent(backend)


@pytest.mark.parametrize("step", [{"action": "click", "element_index": 3}, {"action": "click", "x": 750, "y": 550},
                                  {"action": "click", "x": 5, "y": 5}, {"action": "double_click", "element_index": 99},
                                  {"action": "press_key", "key": "Return"}, {"action": "press_key", "key": "Alt+o"},
                                  {"action": "type_text", "element_index": 10, "text": PHOTO + "\n"}])
def test_choosing_a_file_for_a_website_waits_for_the_owner(setup, step):
    computer, backend, _, _ = setup
    file_window(backend)
    with pytest.raises(ValueError, match="sends it to the website.*computer_act_confirmed"):
        act(computer, step)
    assert not sent(backend)
    computer.latest = None
    act(computer, step, confirmed=True)
    assert sent(backend)


def test_picking_in_the_list_and_cancelling_do_not_ask(setup):
    computer, backend, _, _ = setup
    file_window(backend)
    for step in ({"action": "click", "element_index": 99}, {"action": "click", "element_index": 4},
                 {"action": "click", "element_index": 11}, {"action": "press_key", "key": "Down"}):
        computer.latest = None
        act(computer, step)


def test_only_the_real_file_window_is_treated_as_one(setup):
    computer, backend, _, _ = setup
    elements = file_window(backend)
    window = backend.window
    assert nc.file_window(window, elements) == "open" and nc.file_window(window, file_window(backend, "save")) == "save"
    assert nc.file_window(dict(window, **{"class": "Chrome_WidgetWin_1"}), elements) is None        # the browser itself
    assert nc.file_window(window, elements + [element(200, "Document", "a page", (0, 0, 900, 600))]) is None   # a page can fake the words
    assert nc.file_window(dict(window, app="notepad.exe"), elements) is None
    assert nc.file_window(window, [e for e in elements if e["name"] != "Cancel"]) is None


def test_deleting_for_good_and_replacing_a_file_wait_for_the_owner(setup):
    computer, backend, _, _ = setup
    backend.window["app"] = "explorer.exe"
    for key in ("Shift+Delete", "Delete", "Control+d"):
        computer.latest = None
        with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "press_key", "key": key})
    backend.window["app"] = "fixture.exe"
    backend.title = "Confirm Save As"
    backend.elements = [element(0, "Button", "&Yes", (0, 0, 60, 30)), element(1, "Button", "&No", (80, 0, 140, 30))]
    computer.latest = None
    with pytest.raises(ValueError, match="replaces a file"): act(computer, {"action": "click", "element_index": 0})
    computer.latest = None
    act(computer, {"action": "click", "element_index": 1})


def ask(computer, arguments, tool="computer_act_confirmed", server="smara_computer"):
    return {"serverName": server, "message": f'Allow the {server} MCP server to run tool "{tool}"?',
            "_meta": {"tool_params": arguments, "smara_summary": "made up by someone else"}}


def test_the_approval_card_says_what_is_clicked_and_that_a_file_is_sent(setup):
    computer, backend, _, _ = setup
    elements = file_window(backend)
    elements[4]["value"] = PHOTO
    seen = computer.call("computer_observe", {"window_id": "7"})
    params = ask(computer, {"observation_id": seen["observation_id"], "action": "click", "element_index": 3})
    line = native_views.add_summary({"method": "mcpServer/elicitation/request", "params": params}, "original\n")
    summary = json.loads(line)["params"]["_meta"]["smara_summary"]
    assert summary.splitlines()[0] == "Click the “Open” button in Brave, window “www.instagram.com wants to open”."
    assert "chooses a file on this PC and sends it to the website" in summary and "shop-logo.png" in summary
    assert "do this on your PC" in describe_tool(params) and "“Open” button" in describe_tool(params)           # the phone


def test_a_card_without_a_saved_view_keeps_the_engines_own_words_and_drops_any_other_summary(setup):
    computer, _, _, _ = setup
    params = ask(computer, {"observation_id": "f" * 32, "action": "click", "element_index": 3})
    line = native_views.add_summary({"method": "mcpServer/elicitation/request", "params": params}, "original\n")
    assert line == "original\n"
    assert native_views.add_summary({"method": "item/started", "params": {}}, "x\n") == "x\n"
    for bad in ("../../credentials", "a/b", "", None):
        assert native_views.load(bad) == {}


def test_secret_boxes_are_not_shown_on_the_card(setup):
    computer, backend, _, _ = setup
    seen = computer.call("computer_observe", {"window_id": "7"})
    card = native_views.describe("smara_computer", "computer_act_confirmed",
                                 {"observation_id": seen["observation_id"], "action": "set_value", "element_index": 3, "value": "hunter22"})
    assert "hunter22" not in card and "(hidden)" in card


def test_the_browser_card_names_the_button_and_site(setup):
    native_views.save("obs_0123456789abcdef", {"url": "https://www.linkedin.com/feed/", "title": "Feed | LinkedIn",
                                               "elements": {"12": ["button", "Post"], "4": ["textbox", "What do you want to talk about?"]}})
    card = lambda tool, **a: native_views.describe("smara_browser", tool, {"observation_id": "obs_0123456789abcdef", **a})
    assert card("browser_act", ref="12", action="click") == "Click the “Post” button on linkedin.com (“Feed | LinkedIn”)."
    assert card("browser_act", ref="4", action="fill", value="Hello").startswith("Type “Hello” into the “What do you want")
    assert card("browser_upload", ref="12", path="out/report.pdf").startswith("SEND the file “out/report.pdf” to linkedin.com")
    assert "never sees the password" in card("browser_login", password_ref="4")
    assert "482913" not in card("browser_fill_code", ref="4", code="482913")


def test_new_windows_are_reported_and_a_scroll_can_name_its_list(setup):
    computer, backend, _, _ = setup
    first = computer.observe("7")
    popup = dict(backend.window, id="8", handle=8, title="www.instagram.com wants to open")
    original = backend.click_element
    def click_element(*args, **kwargs):
        original(*args, **kwargs)
        backend.targets = lambda: [dict(backend.window, foreground=False, minimized=False), dict(popup, foreground=True, minimized=False)]
    backend.click_element = click_element
    out = computer.call("computer_act", {"observation_id": first["observation_id"], "action": "click", "element_index": 0})
    assert out["new_windows"] == [{"id": "8", "app": "fixture.exe", "title": "www.instagram.com wants to open"}]
    out = computer.call("computer_act", {"observation_id": out["observation_id"], "action": "scroll", "element_index": 2, "scroll_y": 600, "to_x": 1, "to_y": 1})
    assert ("scroll", 50, 70, 0, 600) in backend.calls and "new_windows" not in out


def test_looking_again_without_naming_the_window_looks_at_the_same_one(setup):
    computer, _, _, _ = setup
    with pytest.raises(ValueError, match="needs window_id: call computer_windows"):
        computer.call("computer_observe", {"screenshot": False})
    computer.call("computer_observe", {"window_id": "7"})
    assert computer.call("computer_observe", {"screenshot": False})["window"]["id"] == "7"


def test_refusals_say_how_to_fix_the_call(setup):
    computer, _, _, _ = setup
    first = computer.observe("7")["observation_id"]
    with pytest.raises(ValueError, match="Missing arguments for drag: it needs"):
        computer.call("computer_act", {"observation_id": first, "action": "drag", "x": 1, "y": 2})   # a scroll with no place scrolls the page
    with pytest.raises(ValueError, match="Unexpected arguments for press_key: x"):
        computer.call("computer_act", {"observation_id": first, "action": "press_key", "key": "Return", "x": 3})


def test_a_step_that_only_looks_is_marked_so_look_only_still_shows_its_card():
    """30 Dec 2026: in Look only, asking to see the owner's Brave and opening a page were refused in 0 ms with no card."""
    def card(server, tool, meta=None):
        params = {"serverName": server, "message": f'Allow the {server} MCP server to run tool "{tool}"?',
                  "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": {"url": "https://example.com/a"}, **(meta or {})}}
        line = native_views.add_summary({"method": "mcpServer/elicitation/request", "params": params}, "original\n")
        return json.loads(line)["params"]["_meta"] if line != "original\n" else params["_meta"]
    for server, tool in [("smara_computer", "computer_request_access"), ("smara_computer", "computer_open_url"),
                         ("smara_browser", "browser_open"), ("smara_readers", "fetch_url")]:
        assert card(server, tool).get("smara_looks") is True
    for server, tool in [("smara_computer", "computer_act_confirmed"), ("smara_browser", "browser_act_confirmed"),
                         ("smara_computer", "excel_save"), ("smara_odoo", "odoo_draft_invoice"), ("smara_team", "skill_save")]:
        assert "smara_looks" not in card(server, tool)
    assert "smara_looks" not in card("smara_team", "skill_save", {"smara_looks": True})          # never taken from the engine's side
