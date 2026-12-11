"""Test helper (not shipped): the browser MCP server exactly as the runtime starts it, confined to one fake local shop.

The program refuses private addresses, and a test shop lives on 127.0.0.1, so this launcher (and nothing in the product)
widens that one check to the shop's own address before serving. Usage: python browser_server_for_tests.py <shop url> <workspace>
"""
import sys

from smara import native_browser

shop, workspace = sys.argv[1], sys.argv[2]
native_browser._is_public_http_url = lambda url: url.startswith(shop + "/") or url == shop
raise SystemExit(native_browser.serve(workspace, [shop], options={"visible": False, "max_actions": 500}))
