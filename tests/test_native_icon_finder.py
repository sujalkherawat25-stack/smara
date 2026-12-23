"""The icon finder (an experiment, off by default): nothing changes while it is off, and nothing it finds gets past an approval."""
import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from smara import native_ask_policy, native_computer as nc, native_icon_finder as finder, native_views
from tests.test_native_computer import act, element, setup  # noqa: F401 - the fixture


def picture(*marks, size=(400, 300)):
    image = Image.new("RGB", size, "white"); draw = ImageDraw.Draw(image)
    for mark in marks: draw.rectangle(mark, fill="black")
    out = io.BytesIO(); image.save(out, "PNG"); return out.getvalue()


BIN = (310, 110, 330, 130)


@pytest.fixture
def page(setup, monkeypatch):  # noqa: F811
    computer, backend, _, tmp = setup
    backend.window["app"] = "brave.exe"; backend.title = "Bills"; backend.shot = picture(BIN)
    backend.elements = [element(0, "Document", "Bills", (0, 40, 400, 300)), element(1, "Text", "INV-7 Patel Stores", (10, 108, 200, 132)),
                        element(2, "Button", "Open report", (10, 200, 110, 220)), element(3, "Button", "", (150, 200, 170, 220)),
                        element(4, "Edit", "Password", (200, 200, 300, 220), password=True, sensitive=True)]
    look = backend.observe
    def observe(target, identity, screenshot=True, text=True):
        out = look(target, identity, screenshot, text)
        return {**out, "elements": out["elements"] if text else [], "image": backend.shot if screenshot else None, "fingerprint": "tree"}
    backend.observe = observe
    monkeypatch.setenv("SMARA_ICON_FINDER", "1")
    answer = {"x": 320, "y": 120, "looks_like": "trash can"}
    monkeypatch.setattr(finder, "find", lambda image, what: dict(answer) if answer else None)
    return computer, backend, answer


def find(computer, what="the printer icon"):
    look = computer.observe("7")
    return computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": what})


def clicks(backend): return [c for c in backend.calls if c[0] in {"click", "click_element", "drag", "type", "key"}]


def auto(args, tool="computer_act_confirmed"):
    """What the runtime would do with this approval request on its own, in the everyday mode."""
    message = {"id": 1, "method": "mcpServer/elicitation/request", "params": {"serverName": "smara_computer", "mode": "form", "requestedSchema": {"type": "object", "properties": {}},
               "message": f'Allow the smara_computer MCP server to run tool "{tool}"?', "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_name": tool, "tool_params": args}}}
    return native_ask_policy.auto_answer(message, "normal")


# ---- off: exactly as before ------------------------------------------------------------------------------------------

def tools_with(value):
    env = {k: v for k, v in os.environ.items() if k != "SMARA_ICON_FINDER"} | {"PYTHONPATH": str(Path(nc.__file__).parents[1])}
    if value is not None: env["SMARA_ICON_FINDER"] = value
    code = "import json;from smara import native_computer as n;print(json.dumps([n.TOOLS,sorted(n.PROMPTED)],sort_keys=True))"
    return json.loads(subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True, timeout=60).stdout)


def test_the_tool_exists_only_when_the_owner_switched_it_on():
    off, on = tools_with(None), tools_with("1")
    assert "computer_find_icon" not in [t["name"] for t in off[0]]
    assert [t["name"] for t in on[0]] == [t["name"] for t in off[0]] + ["computer_find_icon"] and on[0][:-1] == off[0] and on[1] == off[1]
    for other in ("", "0", "true", "yes"): assert tools_with(other) == off          # only the exact value counts


def test_off_the_call_is_refused_and_never_reaches_the_finder(page, monkeypatch):
    computer, _, _ = page
    monkeypatch.delenv("SMARA_ICON_FINDER"); monkeypatch.setattr(finder, "find", lambda *_: pytest.fail("used while off"))
    look = computer.observe("7")
    with pytest.raises(ValueError, match="Invalid computer call"): computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": "a bin"})
    assert not computer.icon_windows and not [e for e in computer.latest["elements"] if e["type"] in {"PictureIcon", nc.ICONS_USED}]


def test_the_new_rule_says_nothing_about_a_look_without_icons():
    elements = [element(0, "Document", "Page", (0, 0, 400, 300)), element(1, "Button", "", (10, 10, 30, 30))]
    for args in ({"action": "click", "x": 200, "y": 200}, {"action": "click", "element_index": 1}, {"action": "drag", "x": 1, "y": 1, "to_x": 5, "to_y": 5},
                 {"action": "type_text", "text": "a", "x": 5, "y": 5}, {"action": "press_key", "key": "Tab"}, {"action": "scroll", "x": 5, "y": 5}):
        assert nc.picture_icon_reason(elements, args) is None


# ---- on: a found icon always asks --------------------------------------------------------------------------------------

STEPS = [{"action": a} for a in ("click", "double_click", "right_click")] + [{"action": "type_text", "text": "x"}]


@pytest.mark.parametrize("step", STEPS)
def test_a_found_icon_needs_the_owner_whatever_the_step(page, step):
    computer, backend, _ = page
    index = find(computer)["element_index"]
    with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {**step, "element_index": index})
    assert not clicks(backend)


@pytest.mark.parametrize("step", STEPS)
def test_the_everyday_mode_never_answers_that_card_by_itself(page, step):
    computer, _, _ = page
    out = find(computer); args = {**step, "observation_id": out["observation_id"]}
    assert auto({**args, "element_index": out["element_index"]}) is None and auto({**args, "x": 320, "y": 120}) is None and auto({**args, "x": 380, "y": 60}) is None
    assert auto({"action": "click", "observation_id": out["observation_id"], "element_index": 2}) is not None        # a named plain button: as before


def test_the_place_cannot_be_clicked_without_the_card_not_even_after_another_look(page):
    computer, backend, _ = page
    find(computer)
    for _ in range(2):
        look = computer.observe("7")["observation_id"]
        for args in ({"action": "click", "x": 320, "y": 120}, {"action": "click", "x": 336, "y": 120}, {"action": "drag", "x": 320, "y": 120, "to_x": 9, "to_y": 9},
                     {"action": "type_text", "text": "x", "x": 320, "y": 120}):
            with pytest.raises(ValueError, match="computer_act_confirmed"): computer.call("computer_act", {"observation_id": look, **args})
            assert auto({"observation_id": look, **args}) is None
    assert not clicks(backend)


def test_several_steps_in_one_call_stop_at_a_found_icon(page):
    computer, backend, _ = page
    out = find(computer)
    done = computer.call("computer_steps", {"observation_id": out["observation_id"], "steps": [{"action": "click", "element_index": 2}, {"action": "click", "element_index": out["element_index"]}]})
    assert done["steps_done"] == 1 and "stopped" in done and [c[0] for c in clicks(backend)] == ["click_element"]


def test_after_the_owner_says_yes_it_is_clicked_at_its_place(page):
    computer, backend, _ = page
    index = find(computer)["element_index"]
    act(computer, {"action": "click", "element_index": index}, confirmed=True)
    assert clicks(backend) == [("click", 320, 120, "left", 1)]


def test_nothing_is_clicked_when_the_picture_changed_while_the_owner_decided(page):
    computer, backend, _ = page
    index = find(computer)["element_index"]; backend.shot = picture()
    with pytest.raises(ValueError, match="screen changed"): act(computer, {"action": "click", "element_index": index}, confirmed=True)
    assert not clicks(backend)


def test_a_moved_window_drops_the_guess(page):
    computer, backend, _ = page
    index = find(computer)["element_index"]; backend.rect = lambda _: [50, 50, 450, 350]
    with pytest.raises(ValueError, match="no longer clearly there"): act(computer, {"action": "click", "element_index": index}, confirmed=True)
    assert not clicks(backend)


def test_the_card_tells_the_owner_it_is_a_guess_in_the_pcs_own_words_not_the_agents(page):
    computer, _, _ = page
    out = find(computer, "a harmless help icon")
    card = native_views.describe("smara_computer", "computer_act_confirmed", {"observation_id": out["observation_id"], "action": "click", "element_index": out["element_index"]})
    assert "looks like trash can" in card and "INV-7 Patel Stores" in card and "guessed" in card and "harmless" not in card


def test_a_control_with_a_name_keeps_its_own_rules(page):
    computer, backend, answer = page
    backend.elements.append(element(5, "Button", "Delete bill", (300, 100, 340, 140)))
    out = find(computer)
    assert out["element_index"] == 5 and "guess" not in out and not computer.icon_windows
    with pytest.raises(ValueError, match="Delete bill"): act(computer, {"action": "click", "element_index": 5})
    answer.update(x=160, y=210)                                    # a button Windows knows but cannot name: still a guess
    out = find(computer); assert out["guess"] is True
    with pytest.raises(ValueError, match="computer_act_confirmed"): act(computer, {"action": "click", "element_index": out["element_index"]})


def test_never_a_secret_box_the_browser_bar_or_a_stale_look(page):
    computer, _, answer = page
    answer.update(x=250, y=210); assert find(computer)["found"] is False
    answer.update(x=250, y=20); assert find(computer)["found"] is False
    old = computer.latest["observation_id"]; computer.observe("7")
    with pytest.raises(ValueError, match="Stale"): computer.call("computer_find_icon", {"observation_id": old, "what": "the bin"})


def test_without_a_record_for_the_card_the_guess_is_dropped(page, monkeypatch):
    computer, backend, _ = page
    look = computer.observe("7"); monkeypatch.setattr(native_views, "save", lambda *_: None)
    with pytest.raises(ValueError, match="could not be recorded"): computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": "the bin"})
    assert not [e for e in computer.latest["elements"] if e["type"] == "PictureIcon"]


def test_no_grant_no_finder(page):
    computer, _, _ = page
    look = computer.observe("7"); nc.write_object(nc.grant_path(computer.workspace), {"enabled": False})
    with pytest.raises(ValueError, match="Computer control is off"): computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": "the bin"})


# ---- the local model's answers ------------------------------------------------------------------------------------------

@pytest.fixture
def model(monkeypatch):
    replies, asked = [], []
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(self.rfile.read(int(self.headers["Content-Length"]))); reply = replies.pop(0)
            body = reply if isinstance(reply, bytes) else json.dumps({"choices": [{"message": {"content": reply}}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *_): pass
    server = HTTPServer(("127.0.0.1", 0), Handler); threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(finder, "PORT", server.server_port); monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    yield replies, asked
    server.shutdown(); server.server_close()


def test_a_find_needs_a_place_and_a_yes(model):
    replies, asked = model
    replies += ["[800,400]", "Yes", 'Trash can. <b>"Click"</b>']
    assert finder.find(picture(BIN), "the bin") == {"x": 320, "y": 120, "looks_like": "Trash can b Click b"[:30]} and len(asked) == 3
    for answers in (["[800,400]", "No"], ["[-1,-1]"], ["[1800,400]"], ["I would click [800,400]"], [""]):
        replies[:] = answers; assert finder.find(picture(BIN), "the bin") is None


def test_no_server_or_a_broken_answer_means_carry_on_without_it(model, monkeypatch):
    replies, _ = model
    replies.append(b"not json")
    with pytest.raises(finder.Unavailable, match="Go on without it"): finder.find(picture(BIN), "the bin")
    monkeypatch.setattr(finder, "PORT", 1)
    with pytest.raises(finder.Unavailable, match="Go on without it"): finder.find(picture(BIN), "the bin")
    assert finder.HOST == "127.0.0.1"
