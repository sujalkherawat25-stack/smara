"""The Browser pane: the app watches Smara's own browser live, and the owner can take it over. Real Chromium, a made-up page."""
import base64
import json
import socket
import time

import pytest

from smara.native_browser import NativeBrowser
from smara.native_browser_control import Control, manage

PAGE = """<!doctype html><title>Sign in</title><body style="margin:0"><input id="code" style="position:absolute;left:0;top:0;width:50%;height:20%">
<button style="position:absolute;left:50%;top:50%;width:50%;height:50%" onclick="document.title='pressed'">Go</button><div style="height:4000px"></div>"""


@pytest.fixture
def pane(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state/desktop.json"))
    monkeypatch.delenv("SMARA_BROWSER_PROFILE", raising=False)
    project = tmp_path / "project"; project.mkdir()
    control = Control(project)
    browser = NativeBrowser(project, ["*"], control=control)
    browser.session = browser.engine.create({}, browser.configure)
    browser.show_live()
    live = control.state()["live"]

    def ask(**request):
        with socket.create_connection(("127.0.0.1", live["port"]), 5) as line:
            line.settimeout(10)
            line.sendall(json.dumps({"token": live["token"], **request}).encode() + b"\n")
            return json.loads(line.makefile().readline() or "null")
    browser.engine._call(browser.engine.page(browser.engine.sessions[browser.session]).set_content(PAGE))
    yield browser, control, ask, project
    browser.end_live(); browser.engine.shutdown()


def first_frame(ask):
    for _ in range(20):
        seen = ask(do="look", since=0)
        if seen.get("frame"):
            return seen
    raise AssertionError("no picture came")


def value(browser, script):
    return browser.engine.evaluate(browser.session, script)


def test_the_pane_sees_the_page_and_only_an_owner_in_control_can_touch_it(pane):
    browser, control, ask, _ = pane
    seen = first_frame(ask)
    assert base64.b64decode(seen["frame"])[:2] == b"\xff\xd8" and seen["title"] == "Sign in" and seen["paused"] is False
    click = {"kind": "click", "x": .25, "y": .1}
    assert "Take control" in ask(do="input", events=[click])["error"]
    browser.latest = {"observation": {}}
    assert ask(do="take") == {"paused": True} and browser.latest is None          # what Smara saw is out of date now
    with pytest.raises(ValueError, match="only the human can resume it: Give back to Smara"):
        browser.owner_allows()
    assert ask(do="input", events=[click, {"kind": "text", "text": "48"}, {"kind": "text", "text": "1516 pasted"}, {"kind": "key", "key": "Backspace"}]) == {"done": True}
    assert value(browser, "document.querySelector('#code').value") == "481516 paste"
    ask(do="input", events=[{"kind": "click", "x": .75, "y": .75}])
    assert ask(do="look", since=0)["title"] == "pressed"
    assert ask(do="input", events=[{"kind": "key", "key": "Control+Shift+i"}])["error"] == "Unknown input"
    assert ask(do="give_back") == {"paused": False}
    browser.owner_allows()


def test_what_was_typed_and_seen_is_kept_nowhere_and_the_token_stays_with_the_app(pane, tmp_path):
    browser, control, ask, project = pane
    first_frame(ask); ask(do="take")
    ask(do="input", events=[{"kind": "click", "x": .25, "y": .1}, {"kind": "text", "text": "hunter-secret"}])
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files and not any(b"hunter-secret" in p.read_bytes() for p in files) and not any(p.suffix in (".jpg", ".png") for p in files)
    assert ask(token="wrong", do="look") is None
    from smara import native_management
    original = native_management.preferences
    native_management.preferences = lambda: {"projects": [{"workspace": str(project)}]}
    try:
        shown = manage({"operation": "browser_control", "action": "status", "workspace": str(project)})["sessions"]
    finally:
        native_management.preferences = original
    assert shown[0]["live"] is True and control.state()["live"]["token"] not in json.dumps(shown)


def test_the_picture_stops_when_nobody_looks_and_the_port_closes_with_the_browser(pane, monkeypatch):
    browser, control, ask, _ = pane
    monkeypatch.setattr("smara.native_browser_live.WATCH_S", .5)
    first_frame(ask)
    live = browser.live
    time.sleep(2.5)
    assert live.cdp is None and live.frame == ""
    assert first_frame(ask)["open"]                      # and comes back when the pane opens again
    port = control.state()["live"]["port"]
    browser.end_live()
    assert not control.state()["live"]
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), 1).close()


def test_the_open_browser_is_found_among_many_left_over_records(pane, monkeypatch):
    # 2 Jan 2027: 168 records of browsers long gone hid the one that was open, and the pane said no page was open.
    browser, control, ask, project = pane
    monkeypatch.setattr("smara.native_management.preferences", lambda: {"projects": [{"workspace": str(project)}]})
    mine = control.state()
    folder = control.path.parent
    for number in range(170):                                       # names before and after the real one, whatever it is
        name = f"{number * 3 // 2:02x}" + "0" * 30
        gone = {**mine, "id": name, "process_created": mine["process_created"] - 1000 - number}
        if number % 2:
            gone["pid"] = 2 ** 31 - 8                                # no such process; the others have a pid Windows gave to a newer one
        (folder / (name + ".json")).write_text(json.dumps(gone), encoding="utf-8")
    shown = manage({"operation": "browser_control", "action": "status", "workspace": str(project)})["sessions"]
    assert [(item["id"], item["live"], item["alive"]) for item in shown] == [(control.id, True, True)]
    (folder / "unreadable.json").write_text("{", encoding="utf-8")
    newer = Control(project)                                         # the next browser clears them away, and only them
    assert {path.stem for path in folder.glob("*.json")} == {control.id, newer.id, "unreadable"}
