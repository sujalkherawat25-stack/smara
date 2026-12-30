"""Ask first, Normal and Plan only, end to end on the browser tools: a scripted model, the real approval settings, the real server.

What runs here, as in the app:
  * a scripted "model" that tries browser_act first and switches to browser_act_confirmed when the reply says so (as the prompt tells it);
  * a "host" that applies the approval_mode of each tool exactly as launch_options writes it for the runtime, shows the owner a card for
    "prompt" tools (the owner answers Yes or No), and answers No to every such card in Plan only (as the app's planDeclines does);
  * the browser MCP server started as a separate program over stdio, like the runtime starts it, on a made-up shop page.
Not the real Codex engine or a real model: it proves the tools, their approval settings and the mode handling fit together.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from smara.native_addresses import KnownAddresses
from smara.native_ask_policy import auto_answer
from smara.native_browser_control import manage
from smara.native_provider import ChatEndpoint, ResponsesAdapter
from smara.native_runtime import launch_options

SHOP = """<!doctype html><title>Corner Shop</title>
<form method="get" action="/search"><input type="search" name="q" aria-label="Search the shop"><button type="submit">Find</button></form>
<a href="/about">About us</a>
<input aria-label="Notes">
<button onclick="fetch('/api/send',{method:'POST',body:'hi'})">Send message</button>
"""
HERE = Path(__file__).resolve().parent


class Server:
    """The browser MCP server as its own program, spoken to over stdio."""
    def __init__(self, shop, workspace, env):
        self.process = subprocess.Popen([sys.executable, str(HERE / "browser_server_for_tests.py"), shop, str(workspace)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", env=env, cwd=workspace)
        self.id = 0
        self.send("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "flow-test", "version": "1"}})

    def send(self, method, params):
        self.id += 1
        self.process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.id, "method": method, "params": params}) + "\n"); self.process.stdin.flush()
        return json.loads(self.process.stdout.readline())["result"]

    def call(self, name, arguments):
        result = self.send("tools/call", {"name": name, "arguments": arguments})
        text = result["content"][0]["text"]
        return result["isError"], (text if result["isError"] else json.loads(text))

    def close(self):
        self.process.stdin.close(); self.process.wait(timeout=60)


class Host:
    """Codex's side of the conversation: approval cards for "prompt" tools, nothing for "approve" ones."""
    def __init__(self, server, approvals, mode, owner):
        self.server, self.approvals, self.mode, self.owner = server, approvals, mode, owner
        self.cards, self.reached, self.declined = [], [], []

    def answered_by_the_relay(self, name, arguments):
        """The relay's own rule for opening an address (native_addresses), as the app gets it; every other step asks here."""
        request = {"id": 1, "method": "mcpServer/elicitation/request", "params": {
            "threadId": "t", "serverName": "smara_browser", "mode": "form", "message": f'Allow the smara_browser MCP server to run tool "{name}"?',
            "_meta": {"codex_approval_kind": "mcp_tool_call", "tool_params": arguments}, "requestedSchema": {"type": "object", "properties": {}}}}
        return name == "browser_open" and bool(auto_answer(request, self.mode, addresses=KnownAddresses()))

    def call(self, name, arguments):
        if self.approvals[name] == "prompt" and not self.answered_by_the_relay(name, arguments):
            self.cards.append((name, arguments.get("action"), arguments.get("ref")))
            answer = False if self.mode == "plan" else self.owner(name, arguments)    # Plan only says No at once, without asking
            if not answer:
                self.declined.append(name)
                return True, "The owner declined this step."
        self.reached.append(name)
        return self.server.call(name, arguments)


def model(host, page, label, action="click", value=None):
    """The scripted model for one step: browser_act, and browser_act_confirmed when the reply says to use it."""
    ref = next(key for key, item in page["elements"].items() if item["name"] == label)
    arguments = {"observation_id": page["observation_id"], "ref": ref, "action": action, **({"value": value} if value is not None else {})}
    failed, reply = host.call("browser_act", arguments)
    if failed and "browser_act_confirmed" in reply:
        failed, reply = host.call("browser_act_confirmed", arguments)
    return failed, reply


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    """One shop and one browser helper for the file (starting Chromium is the slow part); each test starts from the same clean state."""
    tmp_path, patch, posts = tmp_path_factory.mktemp("flow"), pytest.MonkeyPatch(), []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args): pass
        def do_GET(self):
            body = SHOP if self.path == "/" else f"<!doctype html><title>{self.path}</title><p>page {self.path}</p>"
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(body.encode())
        def do_POST(self):
            posts.append(self.path); self.rfile.read(int(self.headers.get("Content-Length") or 0)); self.send_response(200); self.end_headers()

    web = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    shop = f"http://127.0.0.1:{web.server_port}"
    for name, value in (("SMARA_DESKTOP_STATE", str(tmp_path / "state" / "desktop.json")), ("SMARA_AUDIT_DIR", str(tmp_path / "audit")), ("SMARA_BRIDGE_HOME", str(tmp_path / "bridge"))):
        patch.setenv(name, value)
    patch.setattr("smara.native_browser._is_public_http_url", lambda url: url.startswith(shop + "/") or url == shop)
    workspace = tmp_path / "project"; workspace.mkdir()
    adapter = ResponsesAdapter(ChatEndpoint("http://127.0.0.1", "synthetic", ""))
    argv, _ = launch_options(adapter, home=tmp_path / "home", workspace=workspace, browser_origins=[shop])
    approvals = {}
    for item in argv:
        if item.startswith("mcp_servers.smara_browser.tools.") and ".approval_mode=" in item:
            key, value = item.removeprefix("mcp_servers.smara_browser.tools.").split(".approval_mode=")
            approvals[key] = json.loads(value)
    env = {**os.environ, "PYTHONPATH": str(HERE.parent / "src"), "PYTHONIOENCODING": "utf-8"}
    server = Server(shop, workspace, env)
    yield {"server": server, "approvals": approvals, "posts": posts, "shop": shop, "workspace": workspace}
    server.close(); web.shutdown(); web.server_close(); adapter.server.server_close(); adapter.client.close(); patch.undo()


@pytest.fixture(autouse=True)
def clean_start(world):
    world["posts"].clear()
    yield


def set_mode(mode):
    assert manage({"operation": "browser_control", "action": "mode", "mode": mode}) == {"mode": mode}


def start(world, mode, owner=lambda name, arguments: True):
    set_mode(mode)
    host = Host(world["server"], world["approvals"], mode, owner)
    failed, page = host.call("browser_open", {"url": world["shop"] + "/"})
    assert not failed
    return host, page


def test_the_approval_settings_the_runtime_writes_are_what_this_flow_uses(world):
    assert world["approvals"]["browser_act"] == "approve" and world["approvals"]["browser_act_confirmed"] == "prompt"
    assert world["approvals"]["browser_open"] == "prompt" and world["approvals"]["browser_upload"] == "prompt"


def test_normal_routine_steps_run_without_a_card_and_only_the_send_asks(world):
    host, page = start(world, "normal", owner=lambda name, arguments: False)               # the owner would say No to anything asked
    failed, page = model(host, page, "Search the shop", "fill", "red scarf")
    assert not failed
    failed, page = model(host, page, "Find")
    assert not failed and "q=red+scarf" in page["url"]
    failed, page = host.call("browser_open", {"url": world["shop"] + "/"})
    failed, page = model(host, page, "About us")
    assert not failed and page["url"].endswith("/about")
    failed, page = host.call("browser_open", {"url": world["shop"] + "/"})
    failed, reply = model(host, page, "Send message")                                         # the one outward step: a card, and the owner says No
    assert failed and host.cards == [("browser_act_confirmed", "click", next(k for k, v in page["elements"].items() if v["name"] == "Send message"))]
    assert host.declined == ["browser_act_confirmed"] and world["posts"] == []
    assert "browser_act_confirmed" not in host.reached


def test_normal_send_goes_out_only_when_the_owner_says_yes(world):
    host, page = start(world, "normal")
    failed, reply = model(host, page, "Send message")
    assert not failed and len(host.cards) == 1 and host.reached.count("browser_act_confirmed") == 1
    assert world["posts"] == ["/api/send"]


def test_ask_first_every_step_goes_through_a_card(world):
    host, page = start(world, "ask")
    failed, page = model(host, page, "Notes", "fill", "ring the bell")
    assert not failed
    failed, page = model(host, page, "Find")
    assert not failed and [card[0] for card in host.cards] == ["browser_act_confirmed", "browser_act_confirmed"]
    # the routine tool was tried first and told to use the confirmed one: nothing ran without the owner
    assert host.reached.count("browser_act") == 2 and host.reached.count("browser_act_confirmed") == 2


def test_ask_first_a_no_blocks_the_step(world):
    host, page = start(world, "ask", owner=lambda name, arguments: False)
    failed, reply = model(host, page, "Notes", "fill", "ring the bell")
    assert failed and host.declined == ["browser_act_confirmed"] and "browser_act_confirmed" not in host.reached
    failed, snapshot = host.call("browser_observe", {})
    assert not any(item.get("value") == "ring the bell" for item in snapshot["elements"].values())


def test_plan_only_nothing_is_done_and_the_owner_is_never_asked(world):
    host, page = start(world, "plan")
    failed, reply = model(host, page, "Notes", "fill", "ring the bell")                     # told "Plan only": the scripted model stops there
    assert failed and "Look only" in reply and "did not refuse" in reply and host.cards == []
    # a model that tried the confirmed tool anyway is answered No at once, without a card for the owner
    arguments = {"observation_id": page["observation_id"], "ref": next(iter(page["elements"])), "action": "click"}
    failed, reply = host.call("browser_act_confirmed", arguments)
    assert failed and host.declined == ["browser_act_confirmed"] and "browser_act_confirmed" not in host.reached
    # and if a step did get through, the helper itself refuses
    failed, reply = world["server"].call("browser_act_confirmed", arguments)
    assert failed and "Look only" in reply
    failed, snapshot = host.call("browser_observe", {})                                       # looking still works
    assert not failed and snapshot["title"] == "Corner Shop"
    assert world["posts"] == []


def test_the_mode_can_change_in_the_middle_of_a_chat_without_restarting_the_helper(world):
    host, page = start(world, "normal")
    failed, page = model(host, page, "Notes", "fill", "one")
    assert not failed and host.cards == []
    set_mode("ask"); host.mode = "ask"
    failed, page = host.call("browser_observe", {})
    failed, page = model(host, page, "Notes", "fill", "two")
    assert not failed and len(host.cards) == 1
    set_mode("plan"); host.mode = "plan"
    failed, page = host.call("browser_observe", {})
    failed, reply = model(host, page, "Notes", "fill", "three")
    assert failed and "Look only" in reply and len(host.cards) == 1
    set_mode("normal"); host.mode = "normal"
    failed, page = host.call("browser_observe", {})
    failed, page = model(host, page, "Notes", "fill", "four")
    assert not failed and len(host.cards) == 1                                                # Normal again: no new card for a routine step
