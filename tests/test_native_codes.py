"""One-time codes: the PC can ask for one, types the one the owner just gave, and keeps its card for anything about money."""
import json

import pytest

from smara import native_views
from smara.native_ask_policy import auto_answer
from smara.native_codes import GivenCodes, asks_for_code
from test_native_hosted import setup

try:
    import scripted_engine as se
    from test_native_phone_floor import _run
except ImportError:
    se = None

LOGIN = {"url": "https://pizza.example.in/postorder-ui/login-otp", "title": "Order Pizza Online - 2 at 99 each",
         "elements": {"1": ["button", "Send OTP"], "3": ["textbox", "Verification code"], "4": ["button", "Login"]}}
PAY = {"url": "https://pizza.example.in/checkout", "title": "Payment", "elements": {"1": ["button", "Send OTP"], "3": ["textbox", "OTP"], "4": ["button", "Login"]}}


@pytest.fixture
def views(monkeypatch):
    kept = {"obs_login": LOGIN, "obs_pay": PAY, "obs_order": {**LOGIN, "elements": {**LOGIN["elements"], "4": ["button", "Place order"]}},
            "obs_paybutton": {**LOGIN, "elements": {**LOGIN["elements"], "9": ["button", "Pay now"]}}}
    monkeypatch.setattr(native_views, "load", lambda identity: kept.get(identity, {}))


def step(tool, **args):
    return {"id": 9, "method": "mcpServer/elicitation/request", "params": {
        "serverName": "smara_browser", "mode": "form", "message": f'Allow the smara_browser MCP server to run tool "{tool}"?',
        "requestedSchema": {"type": "object", "properties": {}}, "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": args}}}


def given(code="482913", question="Pizza sent an OTP to your phone. What is the code?"):
    codes = GivenCodes()
    codes.question({"id": 4, "method": "item/tool/requestUserInput", "params": {"questions": [{"id": "otp", "header": "OTP", "question": question}]}})
    codes.answer({"id": 4, "result": {"answers": {"otp": {"answers": [code]}}}})
    return codes


def test_the_code_the_owner_just_gave_is_typed_without_a_second_card(views):
    fill = step("browser_fill_code", observation_id="obs_login", ref="3", code="482913", submit_ref="4")
    answer, kind = auto_answer(fill, "normal", codes=given())
    assert answer["result"]["action"] == "accept" and kind == "code_given"
    assert auto_answer(fill, "normal", codes=GivenCodes()) is None                   # a code nobody was asked for
    assert auto_answer(fill, "normal", codes=given("111222")) is None                # another code than the one given
    assert auto_answer(fill, "ask", codes=given()) is None                           # "Ask every step" still asks
    codes = given()
    assert [bool(auto_answer(fill, "normal", codes=codes)) for _ in range(4)] == [True, True, True, False]


def test_a_code_for_money_always_keeps_its_card(views):
    for view in ("obs_pay", "obs_order", "obs_paybutton", "obs_gone"):
        assert auto_answer(step("browser_fill_code", observation_id=view, ref="3", code="482913", submit_ref="4"), "normal", codes=given()) is None, view
    bank = given(question="Your bank sent an OTP to approve the payment of Rs 198. What is it?")
    assert auto_answer(step("browser_fill_code", observation_id="obs_login", ref="3", code="482913"), "normal", codes=bank) is None


def test_send_otp_on_a_sign_in_page_needs_no_card(views):
    def press(view, ref="1"):
        return auto_answer(step("browser_act_confirmed", observation_id=view, ref=ref, action="click"), "normal")
    assert press("obs_login")[1] == "code_requested"
    assert press("obs_pay") is None and press("obs_paybutton") is None and press("obs_login", "4") is None and press("obs_gone") is None


@pytest.mark.parametrize("text, code", [("What is the OTP code?", True), ("Enter the verification code", True), ("Which coupon code should I use?", False),
                                        ("What is your delivery PIN code?", False), ("Which size do you want?", False)])
def test_only_a_one_time_code_is_asked_as_one(text, code):
    assert asks_for_code(text) is code


def question(store, goal, text):
    return store.pending(goal, {"id": 16, "method": "item/tool/requestUserInput", "params": {"questions": [{"id": "q", "header": "Login", "question": text}]}})


def test_another_question_never_leaves_a_phone_task_waiting(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    asked = question(store, goal, "Shall I place the order now?")
    conn.relay()
    assert server.sent("/t-1/ask") == []
    answer = store.consume_response(goal, asked)["result"]["answers"]["q"]["answers"][0]
    assert "NOT a yes to ordering" in answer


def test_what_the_owner_writes_instead_of_the_code_answers_the_question(tmp_path, monkeypatch):
    store, server, conn = setup(tmp_path, monkeypatch)
    conn.pick_up(wait=0)
    goal = store.claim()
    asked = question(store, goal, "The site sent an OTP. What is it?")
    conn.relay()
    assert server.sent("/t-1/ask")[0]["kind"] == "otp"
    server.answers = [{"task_id": "t-1", "request_id": "note:1", "kind": "approval", "answer": "I typed the OTP myself, carry on"}]
    conn.apply_answers()
    assert "I typed the OTP myself" in store.consume_response(goal, asked)["result"]["answers"]["q"]["answers"][0]
    assert store.feedback(goal["id"]) == [] and store.get(goal["id"])["state"] == "running"


def test_the_card_never_shows_the_whole_code(views):
    text = native_views.describe("smara_browser", "browser_fill_code", {"observation_id": "obs_login", "ref": "3", "code": "482913", "submit_ref": "4"})
    assert "482913" not in text and "ending in 13" in text and "Login" in text


@pytest.mark.skipif(se is None or not se.runnable(), reason="needs Windows and the built smara-native.exe (set SMARA_NATIVE_BINARY)")
@pytest.mark.parametrize("phone", [True, False])
def test_the_engine_really_lets_smara_ask_the_owner(tmp_path, monkeypatch, phone):
    """The whole failure of 19 Dec: 'request_user_input is unavailable in Default mode'."""
    from smara import native_goal_runtime
    asked = []

    def answer(method, params, allow):
        asked.append((method, params))
        return {"answers": {q["id"]: {"answers": ["482913"]} for q in params["questions"]}}
    monkeypatch.setattr(native_goal_runtime, "approval_response", answer)
    ask = ("request_user_input", {"questions": [{"id": "otp", "header": "OTP", "question": "What is the OTP?", "options": [
        {"label": "Enter code", "description": "Type it"}, {"label": "Skip", "description": "Stop"}]}]})
    cards, _, model, _ = _run(tmp_path, monkeypatch, [[ask], "done"], phone=phone)
    assert cards == ["item/tool/requestUserInput"], model.tool_results()
    assert any("482913" in r for r in model.tool_results()) and not any("unavailable" in r for r in model.tool_results())


def test_looking_at_coupons_needs_no_card_but_applying_one_does():
    def swiggy(tool):
        message = step(tool)
        message["params"].update(serverName="conn_swiggy_food", message=f'Allow the conn_swiggy_food MCP server to run tool "{tool}"?')
        return auto_answer(message, "normal")
    assert swiggy("fetch_food_coupons") and not swiggy("apply_food_coupon") and not swiggy("place_food_order")


def test_a_number_on_a_sign_in_page_needs_no_card(views, monkeypatch):
    page = {"url": "https://pizza.example.in/postorder-ui/login", "title": "Order Pizza", "elements": {"1": ["textbox", "login-mobileNumber"], "2": ["textbox", "Comment"]}}
    monkeypatch.setattr(native_views, "load", lambda identity: {"in": page, "pay": {**page, "url": "https://bank.example.in/login"},
                                                                "form": {**page, "url": "https://pizza.example.in/contact"}}.get(identity, {}))

    def fill(view, value, ref="1"):
        return bool(auto_answer(step("browser_act_confirmed", observation_id=view, ref=ref, action="fill", value=value), "normal"))
    assert fill("in", "9000000001") and fill("in", "+91 9000000001") and fill("in", "a@example.com")
    assert not fill("in", "hello there") and not fill("in", "9000000001", "2") and not fill("pay", "9000000001") and not fill("form", "9000000001")
