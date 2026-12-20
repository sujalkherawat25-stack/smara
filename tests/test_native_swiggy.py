"""Swiggy connectors: one tap adds them, looking and the cart need no OK, ordering asks."""
from smara import native_connectors as nc
from smara.native_ask_policy import auto_answer


def ask(tool, server="conn_swiggy_food"):
    return {"id": 7, "method": "mcpServer/elicitation/request", "params": {
        "serverName": server, "mode": "form", "message": f'Allow the {server} MCP server to run tool "{tool}"?', "requestedSchema": {"type": "object", "properties": {}},
        "_meta": {"codex_approval_kind": "mcp_tool_call"}}}


def test_looking_and_the_cart_run_without_a_card():
    for tool in ("search_restaurants", "get_restaurant_menu", "update_food_cart", "get_cart", "search_products", "track_order"):
        answered = auto_answer(ask(tool), "normal")
        assert answered and answered[0]["result"]["action"] == "accept", tool


def test_ordering_paying_booking_and_unknown_tools_ask():
    for tool in ("place_food_order", "create_order", "checkout", "apply_coupon", "book_table", "cancel_order", "do_something",
                 "delete_address", "create_address"):
        assert auto_answer(ask(tool), "normal") is None, tool
    assert auto_answer(ask("search_restaurants", server="conn_gmail"), "normal") is None        # only Swiggy's own tools
    assert auto_answer(ask("search_restaurants"), "ask") is None                                 # "Ask every step" asks


def test_add_swiggy_once_and_tell_the_agent_how_to_order(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_CONNECTORS_FILE", str(tmp_path / "connectors.json"))
    listed = nc.manage({"operation": "connectors", "action": "add_swiggy"})["connectors"]
    assert [item["id"] for item in listed] == ["swiggy_food", "swiggy_instamart"] and all(item["sign_in"] for item in listed)
    assert len(nc.manage({"operation": "connectors", "action": "add_swiggy"})["connectors"]) == 2
    settings, environment = nc.runtime_settings()
    assert settings["mcp_servers.conn_swiggy_food.url"] == "https://mcp.swiggy.com/food" and not environment
    line = nc.prompt_line()
    assert "Cash on Delivery" in line and "total" in line and "cannot be cancelled" in line


def test_sign_in_starts_the_engine_login_for_that_connector(tmp_path, monkeypatch):
    monkeypatch.setenv("SMARA_CONNECTORS_FILE", str(tmp_path / "connectors.json"))
    monkeypatch.setenv("SMARA_NATIVE_HOME", str(tmp_path / "home"))
    started = []
    monkeypatch.setattr("smara.native_runtime.native_binary", lambda explicit=None: tmp_path / "smara-native.exe")
    monkeypatch.setattr("subprocess.Popen", lambda argv, **kw: started.append((argv, kw["env"]["CODEX_HOME"])))
    nc.add_swiggy()
    result = nc.manage({"operation": "connectors", "action": "sign_in", "id": "swiggy_instamart"})
    argv, home = started[0]
    assert argv[1:4] == ["mcp", "login", "conn_swiggy_instamart"] and 'mcp_servers.conn_swiggy_instamart.url="https://mcp.swiggy.com/im"' in argv
    assert home.endswith("home") and "browser" in result["notice"]


def test_a_connected_shop_is_used_instead_of_its_site(tmp_path, monkeypatch):
    """20 Dec 2026: a job that said "open Swiggy in Brave" was driven by screen though Swiggy was connected."""
    monkeypatch.setenv("SMARA_CONNECTORS_FILE", str(tmp_path / "connectors.json")); monkeypatch.setattr(nc, "_told", set())
    assert nc.instead_of_site("https://www.swiggy.com/") == "" and nc.shop_line("add a pizza on Swiggy") == ""      # not connected
    nc.manage({"operation": "connectors", "action": "add_swiggy"})
    line = nc.shop_line("Open Swiggy in the owner's browser and add a pizza")
    assert "mcp__conn_swiggy_food__*" in line and "not in a browser" in line
    assert nc.shop_line("open the bank site") == ""
    assert nc.instead_of_site("https://www.zepto.com/") == "" and nc.instead_of_site("https://notswiggy.com/") == ""
    assert "mcp__conn_swiggy_food__*" in nc.instead_of_site("https://www.swiggy.com/restaurants")
    assert nc.instead_of_site("https://www.swiggy.com/restaurants") == ""                   # said once; then the site opens
    nc.toggle("swiggy_food", False); nc.toggle("swiggy_instamart", False); nc._told.clear()
    assert nc.instead_of_site("https://www.swiggy.com/") == ""


def test_both_browsers_point_to_the_connected_shop_first(tmp_path, monkeypatch):
    import inspect
    from smara import native_browser, native_computer
    assert "instead_of_site" in inspect.getsource(native_computer.Computer.open_url) and "instead_of_site" in inspect.getsource(native_browser)
