"""Leaving Look only with one tap, app access re-used in Look only, and screenshots read by Gemma 4 for the apps the owner ticked.

31 Dec 2026: the PC was left in Look only. An employee's LinkedIn job was refused click after click and kept trying, asked for
Brave three times and opened page after page by address (a card each), and the mode menu could not be changed while it worked."""
import io
import json
import time

import httpx
import pytest

from smara import computer_control, native_browser_control, native_computer as nc, native_look, native_views
from smara.native_ask_policy import auto_answer
from smara.native_computer import Computer, grant_path
from smara.native_profiles import write_object
from test_native_computer import Fake


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(nc.time, "sleep", lambda _: None)
    grant = {"id": "g", "enabled": True, "scope": "desktop", "target": {}, "actions": 0, "expires": time.time() + 900}
    write_object(grant_path(tmp_path), grant)
    backend = Fake()
    backend.elements = backend.elements[:3]          # no password box: a screenshot of a screen with one never leaves the PC (below)
    monkeypatch.setattr(native_look, "available", lambda: True)
    return Computer(tmp_path, backend), backend, tmp_path


def png(width=400, height=300):
    from PIL import Image
    stream = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(stream, format="PNG")
    return stream.getvalue()


# ---- Look only: one tap, and no loop ----------------------------------------------------------------------------------------
def test_a_step_look_only_stops_waits_for_switch_to_auto_and_then_goes_ahead(setup, monkeypatch):
    computer, backend, _ = setup
    state = {"mode": "plan", "ticks": 0}
    monkeypatch.setattr(nc, "owner_mode", lambda: state["mode"])
    monkeypatch.setattr(native_browser_control, "LOOK_ONLY_WAIT_S", 25)

    def tick(_):
        state["ticks"] += 1
        if state["ticks"] == 3:
            state["mode"] = "normal"            # the owner presses Switch to Auto a second and a half in
    monkeypatch.setattr(native_browser_control.time, "sleep", tick)
    seen = computer.call("computer_observe", {"window_id": "7"})
    out = computer.call("computer_act", {"observation_id": seen["observation_id"], "action": "click", "element_index": 2})
    assert out["observation_id"] and ("click_element", 2, {"button": "left", "count": 1}) in backend.calls     # the same step went ahead


def test_without_the_tap_the_first_stopped_step_waits_and_every_later_one_is_refused_at_once(setup, monkeypatch):
    computer, backend, _ = setup
    ticks = []
    monkeypatch.setattr(nc, "owner_mode", lambda: "plan")
    monkeypatch.setattr(native_browser_control, "LOOK_ONLY_WAIT_S", 25)
    monkeypatch.setattr(native_browser_control.time, "sleep", ticks.append)
    seen = computer.call("computer_observe", {"window_id": "7"})
    step = {"observation_id": seen["observation_id"], "action": "click", "element_index": 2}
    with pytest.raises(ValueError, match="did not refuse.*Switch to Auto.*do not try again"):
        computer.call("computer_act", step)
    assert len(ticks) == 50                                                      # 25 seconds, in half seconds
    for name in ("computer_act", "computer_act_confirmed", "computer_steps"):
        args = {"observation_id": seen["observation_id"], "steps": [{"action": "click", "element_index": 2}]} if name == "computer_steps" else step
        with pytest.raises(ValueError, match="Look only"):
            computer.call(name, args)
    assert len(ticks) == 50                                                      # no second wait in this chat
    assert not any(call[0].startswith("click") for call in backend.calls)


def test_look_only_switched_on_again_later_waits_again(monkeypatch):
    state, ticks = {"mode": "plan"}, []
    monkeypatch.setattr(native_browser_control.time, "sleep", ticks.append)
    wait = native_browser_control.LookOnlyWait(lambda: state["mode"], seconds=2)
    assert not wait.allows() and not wait.allows() and len(ticks) == 4           # one wait, then refused at once
    state["mode"] = "normal"
    assert wait.allows()
    state["mode"] = "plan"
    assert not wait.allows() and len(ticks) == 8                                  # a new stretch of Look only waits once more


def test_the_wait_is_only_for_look_only():
    calls = []
    for mode in ("normal", "ask"):
        assert native_browser_control.LookOnlyWait(lambda: calls.append(1) or mode, seconds=25).allows()
    assert len(calls) == 2                                                       # one look at the mode, no waiting


def test_the_browser_and_screen_refusals_name_the_button_and_say_not_to_work_around_it():
    from smara.native_browser import PLAN_ONLY
    for text in (PLAN_ONLY, nc.LOOK_ONLY):
        assert "did not refuse" in text and "Switch to Auto" in text and "do not try again" in text and "opening pages" in text


# ---- Look only: the same apps again ------------------------------------------------------------------------------------------
def access(apps):
    return {"id": 7, "method": "mcpServer/elicitation/request",
            "params": {"threadId": "t", "serverName": "smara_computer", "mode": "form",
                       "message": 'Allow the smara_computer MCP server to run tool "computer_request_access"?',
                       "requestedSchema": {"type": "object", "properties": {}},
                       "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": {"apps": apps, "minutes": 20, "reason": "read the feed"}}}}


def test_in_look_only_the_same_apps_allowed_a_short_while_ago_need_no_new_card(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    workspace = tmp_path / "project"; workspace.mkdir()
    assert auto_answer(access(["brave"]), "plan", workspace) is None                                  # never allowed before: a card
    write_object(grant_path(workspace), {"id": "g", "enabled": True, "actions": 0, "created": time.time() - 600,
                                         "expires": time.time() + 600, "scope": "apps", "apps": ["brave.exe"]})
    response, kind = auto_answer(access(["brave"]), "plan", workspace)
    assert response["result"]["action"] == "accept" and kind == "computer_request_access_renewed"
    assert auto_answer(access(["brave", "excel"]), "plan", workspace) is None                         # a new app still asks
    assert auto_answer(access(["brave"]), "ask", workspace) is None                                   # Ask every step asks
    command = {"id": 3, "method": "item/commandExecution/requestApproval", "params": {"command": ["powershell.exe", "-Command", "Get-Process"]}}
    assert auto_answer(command, "plan") is None                                                       # nothing else changed in Look only


# ---- screenshots: off until the owner ticks an app ----------------------------------------------------------------------------
def test_screenshot_apps_are_off_until_ticked_and_the_cards_tick_adds_to_them(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    assert computer_control.picture_apps() == [] and computer_control.view()["picture_apps"] == []
    assert computer_control.save_picture_apps(["brave"], add=True) == ["brave.exe"]                  # the access card's tick
    assert computer_control.save_picture_apps(["excel.exe"], add=True) == ["brave.exe", "excel.exe"]
    assert computer_control.save_picture_apps(["excel.exe"]) == ["excel.exe"]                         # Settings replaces the list
    assert computer_control.save_picture_apps(["powershell"]) == []                                   # never controlled, never added
    with pytest.raises(ValueError, match="Not an app"):
        computer_control.save_picture_apps(["a madeup thing"])
    computer_control.pictures_path().write_text("{oops", encoding="utf-8")
    assert computer_control.picture_apps() == []                                                      # a damaged file sends nothing


def test_look_is_refused_for_an_app_the_owner_did_not_tick_and_nothing_is_sent(setup, monkeypatch):
    computer, _, _ = setup
    sent = []
    monkeypatch.setattr(native_look, "ask", lambda *a, **k: sent.append(a))
    with pytest.raises(ValueError, match="may not be sent.*Nothing was sent"):
        computer.call("computer_look", {"window_id": "7", "find": "the X"})
    assert sent == [] and "picture_model" not in computer.call("computer_observe", {"window_id": "7"})
    assert nc.approval_mode("computer_look") == "approve" and "computer_look" not in nc.CHANGING     # no card; allowed in Look only


def test_signed_out_a_look_is_neither_offered_nor_tried_and_the_last_look_stays_good(setup, monkeypatch):
    computer, backend, _ = setup
    computer_control.save_picture_apps(["fixture.exe"])
    monkeypatch.setattr(native_look, "available", lambda: False)
    sent = []
    monkeypatch.setattr(native_look, "ask", lambda *a, **k: sent.append(a))
    seen = computer.call("computer_observe", {"window_id": "7"})
    assert "picture_model" not in seen                                          # not offered
    looks = len([c for c in backend.calls if c[0] == "observe"])
    with pytest.raises(ValueError, match="not signed in to Smara.*Nothing was sent.*Do not try computer_look again"):
        computer.call("computer_look", {"window_id": "7", "find": "the X"})
    assert sent == [] and len([c for c in backend.calls if c[0] == "observe"]) == looks   # no new look taken
    computer.call("computer_act", {"observation_id": seen["observation_id"], "action": "click", "element_index": 2})   # still good


def test_a_place_inside_a_listed_control_is_that_control_so_its_own_name_is_checked(setup, monkeypatch):
    computer, backend, _ = setup
    computer_control.save_picture_apps(["fixture.exe"])
    monkeypatch.setattr(native_look, "ask", lambda image, find: {"found": True, "label": "Tick", "answer": "", "rect": [10, 32, 40, 48]})
    assert computer.call("computer_observe", {"window_id": "7"})["picture_model"].startswith("allowed")
    out = computer.call("computer_look", {"window_id": "7", "find": "the round button"})
    assert out["found"] and out["element_index"] == 1 and out["name"] == "Send invoice" and "Gemma 4" in out["sent_to"]
    with pytest.raises(ValueError, match="computer_act_confirmed"):                                   # a Send still asks the owner
        computer.call("computer_act", {"observation_id": out["observation_id"], "action": "click", "element_index": out["element_index"]})


def test_a_place_with_no_control_becomes_a_picture_item_that_can_be_clicked(setup, monkeypatch):
    computer, backend, _ = setup
    computer_control.save_picture_apps(["fixture.exe"])
    monkeypatch.setattr(native_look, "ask", lambda image, find: {"found": True, "label": "Close", "answer": "An X at the top right", "rect": [300, 10, 320, 30]})
    out = computer.call("computer_look", {"window_id": "7", "find": "the X that closes the popup"})
    number = out["element_index"]
    assert out["found"] and out["name"] == "Close" and number not in {e["index"] for e in backend.elements}     # a new number
    shown = native_views.load(out["observation_id"])
    assert any(e["index"] == number and e["type"] == "PictureText" and e["name"] == "Close" for e in shown["elements"])   # a card can name it
    computer.call("computer_act", {"observation_id": out["observation_id"], "action": "click", "element_index": number})
    assert ("click", 310, 20, "left", 1) in backend.calls


def test_nothing_found_says_so(setup, monkeypatch):
    computer, backend, _ = setup
    computer_control.save_picture_apps(["fixture.exe"])
    monkeypatch.setattr(native_look, "ask", lambda image, find: {"found": False, "label": "", "answer": "No popup is open.", "rect": None})
    out = computer.call("computer_look", {"window_id": "7", "find": "the X"})
    assert out["found"] is False and "Do not send the picture again" in out["note"] and out["answer"] == "No popup is open."
    assert not any(call[0].startswith("click") for call in backend.calls)


# ---- the picture model's answer ----------------------------------------------------------------------------------------------
def test_the_models_answer_becomes_a_place_on_the_window():
    got = native_look.parse('```json\n{"found": true, "label": "Close", "box_2d": [100, 900, 150, 950], "answer": "The X"}\n```', 800, 600)
    assert got == {"found": True, "label": "Close", "answer": "The X", "rect": [720, 60, 760, 90]}
    assert native_look.parse('{"found": false, "box_2d": []}', 800, 600)["found"] is False
    assert native_look.parse('{"found": true, "box_2d": [500, 500, 400, 600]}', 800, 600)["found"] is False      # upside down
    assert native_look.parse('{"found": true, "box_2d": [-5, 0, 2000, 10]}', 800, 600)["rect"] == [0, 0, 8, 600]  # kept on the picture
    for text in ("I cannot see it", "[1, 2]", '{"found": tru'):
        with pytest.raises(native_look.LookError):
            native_look.parse(text, 800, 600)


@pytest.mark.parametrize("app, title, extra, why", [
    ("brave.exe", "HDFC Bank NetBanking - Brave", None, "money, tax, payment"),       # a ticked browser on a bank page
    ("brave.exe", "Goods and Services Tax - Brave", None, "money, tax, payment"),
    ("fixture.exe", "Enter OTP", None, "sign-in code"),
    ("fixture.exe", "Fixture", {"index": 3, "type": "Edit", "name": "Password", "password": True, "sensitive": True}, "password, code or card"),
    ("fixture.exe", "Fixture", {"index": 3, "type": "Edit", "name": "Card number", "password": False, "sensitive": True}, "password, code or card"),
])
def test_a_screenshot_of_a_money_code_or_password_screen_is_never_sent_even_for_a_ticked_app(setup, monkeypatch, app, title, extra, why):
    # Review of PR 392 (31 Dec 2026): a browser ticked for LinkedIn may later show a bank or tax page, or a password or card field.
    from test_native_computer import element
    computer, backend, _ = setup
    backend.window = dict(backend.window, app=app, exe=app, title=title)
    backend.title = title
    if extra:
        backend.elements.append(element(extra["index"], extra["type"], extra["name"], (0, 90, 100, 110),
                                        password=extra["password"], sensitive=extra["sensitive"]))
    computer_control.save_picture_apps([app])
    sent = []
    monkeypatch.setattr(native_look, "ask", lambda *a, **k: sent.append(a))
    with pytest.raises(ValueError, match=why + ".*never sent.*Nothing was sent"):
        computer.call("computer_look", {"window_id": "7", "find": "the X"})
    assert sent == []


def test_a_big_screenshot_is_made_smaller_before_it_is_sent():
    from PIL import Image
    small, width, height = native_look.shrink(png(2560, 1440))
    assert (width, height) == (2560, 1440) and max(Image.open(io.BytesIO(small)).size) == native_look.MAX_SIDE
    same = png(400, 300)
    assert native_look.shrink(same) == (same, 400, 300)


VIA = ("https://smara.test/munim", {"Authorization": "Bearer sma_test"})


def test_one_screenshot_goes_to_gemma4_through_smaras_own_model_api_and_a_failure_says_what_to_do():
    seen = {}

    def answer(request):
        seen.update(url=str(request.url), auth=request.headers.get("authorization"), body=json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"found": true, "label": "Close", "box_2d": [0, 0, 100, 100], "answer": "x"}'}}]})
    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        got = native_look.ask(png(), "the X", via=VIA, client=client)
    # the same server API and owner token as Smara's chat model; no key of any provider on this PC
    assert seen["url"] == "https://smara.test/munim/bridge/llm/v1/chat/completions" and seen["auth"] == "Bearer sma_test"
    assert seen["body"]["model"] == "gemma4"
    parts = seen["body"]["messages"][0]["content"]
    assert "the X" in parts[0]["text"] and parts[1]["image_url"]["url"].startswith("data:image/png;base64,") and len(parts) == 2
    assert got["rect"] == [0, 0, 40, 30]
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500, json={"error": "secret detail"}))) as client:
        with pytest.raises(native_look.LookError, match=r"error \(500\)") as failed:
            native_look.ask(png(), "the X", via=VIA, client=client)
    assert "secret detail" not in str(failed.value)
    limit = {"error": {"message": "Today's Smara usage limit is reached."}}
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429, json=limit))) as client:
        with pytest.raises(native_look.LookError, match="usage limit is reached. No picture was read"):
            native_look.ask(png(), "the X", via=VIA, client=client)
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(401))) as client:
        with pytest.raises(native_look.LookError, match="sign in again"):
            native_look.ask(png(), "the X", via=VIA, client=client)
    with pytest.raises(native_look.LookError, match="Say what to find"):
        native_look.ask(png(), "  ", via=VIA)


def test_signed_out_nothing_is_sent_and_no_sarvam_key_is_needed_or_used(monkeypatch):
    from smara import native_documents, native_voice
    monkeypatch.setattr(native_voice, "hosted_route", lambda: None)
    monkeypatch.setattr(native_documents, "sarvam_key", lambda *a: pytest.fail("the owner's own Sarvam key is never used"))
    assert native_look.available() is False
    with pytest.raises(native_look.LookError, match="not signed in to Smara.*Nothing was sent"):
        native_look.ask(png(), "the X")


def test_an_icon_the_picture_model_calls_send_still_asks_the_owner(setup, monkeypatch):
    # The real Gemma 4 named a paper-plane icon "Send" (31 Dec 2026 try): a click on it is an outward step like any other.
    computer, backend, _ = setup
    computer_control.save_picture_apps(["fixture.exe"])
    monkeypatch.setattr(native_look, "ask", lambda image, find: {"found": True, "label": "Send", "answer": "", "rect": [300, 250, 340, 280]})
    out = computer.call("computer_look", {"window_id": "7", "find": "the button that sends the message"})
    with pytest.raises(ValueError, match="computer_act_confirmed"):
        computer.call("computer_act", {"observation_id": out["observation_id"], "action": "click", "element_index": out["element_index"]})
    assert not any(call[0].startswith("click") for call in backend.calls)
