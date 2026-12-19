"""Zepto connector: one tap adds it, looking, the cart and a bill preview need no OK, a real order always asks."""
from smara import native_connectors as nc
from smara.native_ask_policy import auto_answer


def ask(tool, args=None, server="conn_zepto"):
    meta = {"codex_approval_kind": "mcp_tool_call"}
    if args is not None:
        meta["tool_params"] = args
    return {"id": 7, "method": "mcpServer/elicitation/request", "params": {
        "serverName": server, "mode": "form", "message": f'Allow the {server} MCP server to run tool "{tool}"?',
        "requestedSchema": {"type": "object", "properties": {}}, "_meta": meta}}


ORDERS = ("create_order", "create_online_payment_order", "create_wallet_order", "create_upi_reserve_pay_order")


def test_looking_the_cart_and_a_bill_preview_run_without_a_card():
    for tool in ("search_products", "search_multiple_products", "update_cart", "view_cart", "select_saved_address",
                 "get_payment_methods", "check_payment_status", "list_order_history"):
        answered = auto_answer(ask(tool, {}), "normal")
        assert answered and answered[0]["result"]["action"] == "accept", tool
    for tool in ORDERS:
        assert auto_answer(ask(tool, {"confirmOrder": False}), "normal"), tool


def test_a_real_order_and_anything_unclear_asks():
    for tool in ORDERS:
        for args in ({"confirmOrder": True}, {"confirmOrder": "false"}, {"confirmOrder": 0}, {"confirmOrder": None}, {}, None, "x"):
            assert auto_answer(ask(tool, args), "normal") is None, (tool, args)
    for tool in ("add_saved_address", "update_user_name", "update_drop_zone", "get_user_details", "cancel_order", "search_and_buy"):
        assert auto_answer(ask(tool, {"confirmOrder": False}), "normal") is None, tool
    assert auto_answer(ask("view_cart", {}, server="conn_zepto_2"), "normal") is None
    assert auto_answer(ask("view_cart", {}), "ask") is None and auto_answer(ask(ORDERS[0], {"confirmOrder": False}), "ask") is None


def test_add_zepto_once_and_tell_the_agent_how_to_order(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_CONNECTORS_FILE", str(tmp_path / "connectors.json"))
    nc.manage({"operation": "connectors", "action": "add_swiggy"})
    assert "Zepto" not in nc.prompt_line()
    for _ in range(2):
        listed = nc.manage({"operation": "connectors", "action": "add_zepto"})["connectors"]
    assert [item["id"] for item in listed] == ["swiggy_food", "swiggy_instamart", "zepto"] and listed[-1]["sign_in"]
    assert nc.runtime_settings()[0]["mcp_servers.conn_zepto.url"] == "https://mcp.zepto.co.in/mcp"
    line = nc.prompt_line()
    assert "written with ₹ is in rupees" in line and "in paise, so that is ₹47" in line and "confirmOrder true" in line and "never order twice" in line and "Instamart or Zepto" in line


def test_zepto_sign_in_comes_back_to_localhost_and_swiggy_is_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_CONNECTORS_FILE", str(tmp_path / "connectors.json"))
    monkeypatch.setenv("SMARA_NATIVE_HOME", str(tmp_path / "home"))
    started = []
    monkeypatch.setattr("smara.native_runtime.native_binary", lambda explicit=None: tmp_path / "smara-native.exe")
    monkeypatch.setattr("subprocess.Popen", lambda argv, **kw: started.append(argv))
    nc.add_swiggy()
    nc.add_zepto()
    nc.sign_in("zepto")
    nc.sign_in("swiggy_food")
    port = next(a for a in started[0] if a.startswith("mcp_oauth_callback_port=")).split("=")[1]
    assert int(port) > 0 and f'mcp_oauth_callback_url="http://localhost:{port}/callback"' in started[0]
    assert not any("127.0.0.1" in a for a in started[0]) and not any("callback" in a for a in started[1])
