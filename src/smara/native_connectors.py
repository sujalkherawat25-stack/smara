"""Connectors: extra tools the owner plugs in (Gmail, Sheets, Notion, any service that offers an MCP server).

The owner adds a connector in Settings; agents cannot add, change or remove one. Every tool a connector offers asks the
owner's OK in the chat before it runs (approval mode "prompt"), so a connector can read and act only as far as the owner
allows, call by call. Access tokens are kept encrypted with Windows DPAPI, handed to the runtime through its process
environment (never on a command line, in the roster or in the chat), and never shown again in the UI.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlparse

from .native_profiles import protect, read_object, state_path, unprotect, write_object

MAX_CONNECTORS = 12
_ID = re.compile(r"^[a-z][a-z0-9_]{1,23}$")
_ENV = re.compile(r"^[A-Z][A-Z0-9_]{1,39}$")
RESERVED = {"playwright", "codex_apps"}
COMMANDS = {"npx", "uvx", "node", "python", "python3", "docker", "deno", "bunx"}


def store_path() -> Path:
    override = os.environ.get("SMARA_CONNECTORS_FILE")      # tests and evals only
    return Path(override) if override else state_path().parent / "connectors.json"


def _load() -> list[dict]:
    items = read_object(store_path()).get("connectors")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _save(items: list[dict]) -> None:
    write_object(store_path(), {"connectors": items})


# Swiggy's own connectors (food and groceries, Cash on Delivery). They sign in with the owner's Swiggy number and OTP in the
# browser; the sign-in comes back to this PC (Swiggy allows that for apps on the owner's own computer), so no token is pasted here.
SWIGGY = (("swiggy_food", "Swiggy Food", "https://mcp.swiggy.com/food"),
          ("swiggy_instamart", "Swiggy Instamart", "https://mcp.swiggy.com/im"))
# Zepto's own connector (github.com/zeptonow/mcp): groceries, paid in cash, by UPI or card link, or from Zepto Cash.
ZEPTO = (("zepto", "Zepto", "https://mcp.zepto.co.in/mcp"),)
# Zepto's sign-in server refuses (403) any request holding a numeric address, which is the engine's default way back to this PC.
# It allows http://localhost, which its guide lists, so sign-in there names this PC that way.
LOCALHOST_SIGN_IN = {"mcp.zepto.co.in"}


def server_name(identity: str) -> str:
    return "conn_" + identity


def env_name(identity: str, suffix: str) -> str:
    return f"SMARA_CONN_{identity.upper()}_{suffix}"


def public(item: dict) -> dict:
    """What the UI may see: never a token or an env value."""
    return {"id": item["id"], "label": item.get("label", item["id"]), "kind": item["kind"], "url": item.get("url", ""),
            "command": item.get("command", ""), "args": item.get("args", []), "enabled": bool(item.get("enabled", True)),
            "has_token": bool(item.get("token")), "env_names": sorted((item.get("env") or {})), "sign_in": bool(item.get("sign_in"))}


def listing() -> dict:
    from .native_odoo import listing as odoo_listing      # the owner's Odoo has its own record (business/odoo.json), never its key
    try:
        odoo = odoo_listing()
    except (OSError, RuntimeError, ValueError):
        odoo = {"odoo": {"connected": False}}
    return {"connectors": [public(item) for item in _load()], "limit": MAX_CONNECTORS, **odoo}


def _slug(label: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
    if not base or not base[0].isalpha():
        base = "svc_" + base
    return base[:24].rstrip("_")


def _url(value: object) -> str:
    parsed = urlparse(str(value or "").strip())
    local = parsed.hostname in {"127.0.0.1", "localhost"}
    if not parsed.hostname or parsed.username or parsed.password or (parsed.scheme != "https" and not (parsed.scheme == "http" and local)):
        raise ValueError("Use the connector's https address (no password inside the link)")
    return parsed.geturl()


def save(request: dict) -> dict:
    label = str(request.get("label") or "").strip()[:60]
    if not label:
        raise ValueError("Give the connector a name, like Gmail")
    kind = request.get("kind")
    if kind not in ("http", "stdio"):
        raise ValueError("Choose a web address or a local command")
    items = _load()
    existing = next((item for item in items if item["id"] == request.get("id")), None) if request.get("id") else None
    identity = existing["id"] if existing else _slug(label)
    if not _ID.match(identity) or identity.startswith("smara") or identity in RESERVED:
        raise ValueError("Pick a different name for this connector")
    if not existing and any(item["id"] == identity for item in items):
        raise ValueError("A connector with that name already exists")
    if not existing and len(items) >= MAX_CONNECTORS:
        raise ValueError(f"At most {MAX_CONNECTORS} connectors; remove one first")
    item: dict = {"id": identity, "label": label, "kind": kind, "enabled": request.get("enabled", True) is not False}
    if kind == "http":
        item["url"] = _url(request.get("url"))
    else:
        command = str(request.get("command") or "").strip()
        if Path(command).stem.lower() not in COMMANDS:
            raise ValueError("The command must be one of: " + ", ".join(sorted(COMMANDS)))
        args = request.get("args") or []
        if not isinstance(args, list) or len(args) > 20 or any(not isinstance(a, str) or len(a) > 300 or "\n" in a for a in args):
            raise ValueError("Arguments must be a short list of plain text")
        item.update({"command": command, "args": args})
        env = request.get("env") or {}
        if not isinstance(env, dict) or len(env) > 10:
            raise ValueError("At most 10 settings")
        old = (existing or {}).get("env") or {}
        item["env"] = {}
        for key, value in env.items():
            if not _ENV.match(str(key)):
                raise ValueError("Setting names look like GITHUB_TOKEN")
            if value in (None, "") and key in old:
                item["env"][key] = old[key]             # blank on edit keeps the stored value
            elif isinstance(value, str) and 0 < len(value) <= 600:
                item["env"][key] = protect(value)
            else:
                raise ValueError(f"Give {key} a value")
    token = request.get("token")
    if isinstance(token, str) and token.strip():
        if len(token) > 600:
            raise ValueError("That access token is too long")
        item["token"] = protect(token.strip())
    elif existing and existing.get("token") and not request.get("clear_token"):
        item["token"] = existing["token"]
    items = [i for i in items if i["id"] != identity] + [item]
    _save(sorted(items, key=lambda i: i["id"]))
    return listing()


def remove(identity: str) -> dict:
    _save([item for item in _load() if item["id"] != identity])
    return listing()


def toggle(identity: str, enabled: bool) -> dict:
    items = _load()
    for item in items:
        if item["id"] == identity:
            item["enabled"] = enabled
    _save(items)
    return listing()


def add_swiggy() -> dict:
    """Adds Swiggy Food and Instamart (an existing one is kept as it is). Signing in is a separate tap per service."""
    return _add_shop(SWIGGY)


def add_zepto() -> dict:
    return _add_shop(ZEPTO)


def _add_shop(services) -> dict:
    items = _load()
    have = {item["id"] for item in items}
    for identity, label, url in services:
        if identity in have:
            continue
        if len(items) >= MAX_CONNECTORS:
            raise ValueError(f"At most {MAX_CONNECTORS} connectors; remove one first")
        items.append({"id": identity, "label": label, "kind": "http", "enabled": True, "url": url, "sign_in": True})
    _save(sorted(items, key=lambda i: i["id"]))
    return listing()


def _sign_in_return(url: str) -> list[str]:
    """Engine options for a service that only accepts http://localhost as the way back, on a port that is free now."""
    if urlparse(url).hostname not in LOCALHOST_SIGN_IN:
        return []
    import socket
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    return ["-c", f"mcp_oauth_callback_port={port}", "-c", f'mcp_oauth_callback_url="http://localhost:{port}/callback"']


def sign_in(identity: str) -> dict:
    """Opens the service's own sign-in page in the owner's browser; the engine keeps what comes back, never this app or the chat."""
    import subprocess
    from .native_runtime import native_binary, runtime_home
    item = next((item for item in _load() if item["id"] == identity), None)
    if not item or item["kind"] != "http":
        raise ValueError("Only a web-address connector signs in this way")
    name = server_name(identity)
    home = runtime_home()
    home.mkdir(parents=True, exist_ok=True)
    environment = {**os.environ, "CODEX_HOME": str(home.resolve())}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    url = _url(item["url"])
    subprocess.Popen([str(native_binary()), "mcp", "login", name, "-c", f"mcp_servers.{name}.url=" + __import__("json").dumps(url),
                      *_sign_in_return(url)], env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
    result = listing()
    result["notice"] = f"{item.get('label', identity)} sign-in opened in your browser. Sign in there; then it works in your next message."
    return result


def switched_off() -> dict:
    """Engine settings that take every enabled connector away from one chat or job. Each keeps its own address or command, so
    the setting is valid whether or not the running engine has met that connector yet."""
    settings: dict = {}
    for item in _load():
        if not item.get("enabled", True) or not item.get("id"):
            continue
        name = "mcp_servers." + server_name(str(item["id"]))
        where = {f"{name}.url": item["url"]} if item.get("url") else {f"{name}.command": item["command"]} if item.get("command") else None
        if where:
            settings.update({f"{name}.enabled": False, **where})
    from .native_odoo import switched_off as odoo_off
    settings.update(odoo_off())
    return settings


def runtime_settings() -> tuple[dict, dict]:
    """Dotted runtime settings and the environment values for every enabled connector. A broken record is skipped."""
    settings: dict = {}
    environment: dict = {}
    for item in _load():
        try:
            if not item.get("enabled", True):
                continue
            name = "mcp_servers." + server_name(item["id"])
            settings.update({f"{name}.enabled": True, f"{name}.required": False, f"{name}.startup_timeout_sec": 30,
                             f"{name}.tool_timeout_sec": 90, f"{name}.default_tools_approval_mode": "prompt"})
            if item["kind"] == "http":
                settings[f"{name}.url"] = _url(item["url"])
                if item.get("token"):
                    variable = env_name(item["id"], "BEARER")
                    settings[f"{name}.bearer_token_env_var"] = variable
                    environment[variable] = unprotect(item["token"])
            else:
                settings[f"{name}.command"] = item["command"]
                settings[f"{name}.args"] = list(item.get("args") or [])
                names = []
                for key, value in (item.get("env") or {}).items():
                    variable = env_name(item["id"], key)
                    environment[variable] = unprotect(value)
                    names.append(variable)
                if names:
                    settings[f"{name}.env_vars"] = names
        except (KeyError, ValueError, OSError):
            for key in [k for k in settings if k.startswith("mcp_servers." + server_name(str(item.get("id"))) + ".")]:
                settings.pop(key)
    return settings, environment


SHOP_SITES = {"swiggy.com": (("swiggy_food", "swiggy_instamart"), "Swiggy"), "zepto.com": (("zepto",), "Zepto"), "zeptonow.com": (("zepto",), "Zepto")}
_told: set = set()


def connected(identities) -> list[str]:
    """Which of these services the owner has added and switched on."""
    return [item["id"] for item in _load() if item.get("id") in identities and item.get("enabled", True)]


def instead_of_site(url) -> str:
    """Why the shop's site should not be opened yet: the owner's own connection to it does the job. Said once per agent: opening it
    again goes through, for a connection that is signed out or lacks what is needed. 20 Dec 2026: a pizza job drove swiggy.com by
    screen for ten minutes and never pressed ADD, with Swiggy connected the whole time."""
    from urllib.parse import urlsplit
    host = (urlsplit(str(url)).hostname or "").lower()
    for site, (identities, label) in SHOP_SITES.items():
        if host != site and not host.endswith("." + site): continue
        have = connected(identities)
        if not have or label in _told: return ""
        _told.add(label)
        tools = " and ".join(f"mcp__{server_name(i)}__*" for i in have)
        return (f"{label} is connected, signed in to the owner's own account: use the {tools} tools for this (search, menu, address, cart), "
                "also when the task says to open the site or a browser. The cart is the same account's. Only if those tools "
                "are missing or fail, open the site again and say why")
    return ""


def shop_line(task) -> str:
    """For a job from the chat that names a shop the owner connected here: which tools do it."""
    text = str(task or "").lower()
    lines = []
    for identities, label, words in ((("swiggy_food", "swiggy_instamart"), "Swiggy", r"swiggy|instamart"), (("zepto",), "Zepto", r"zepto")):
        have = connected(identities)
        if have and re.search(rf"\b(?:{words})\b", text):
            lines.append(f"{label} is connected on this PC: do this with the " + " and ".join(f"mcp__{server_name(i)}__*" for i in have)
                         + " tools, not in a browser, even where the text above says to open a site; only the owner's own words asking for their browser change that. The owner's addresses and "
                           "account are already there. If those tools are missing or fail, say so and then use the browser.")
    return " ".join(lines)


def prompt_line() -> str:
    """One line for the agent's prompt naming the connected services, or '' when there are none."""
    enabled = [item for item in _load() if item.get("enabled", True)]
    if not enabled:
        return ""
    line = ("Connected services the owner added: " + ", ".join(item.get("label", item["id"]) for item in enabled) + ". Their tools are "
            "named mcp__conn_<name>__<tool>. Always use them for that service, also when the task says to open its site or a browser; "
            "the browser is only for when they are missing or fail. Calls ask the owner unless said otherwise here.")
    if any(item["id"].startswith("swiggy_") for item in enabled):
        line += (" Food and grocery orders go through the Swiggy tools, on the owner's own Swiggy account, Cash on Delivery only. "
                 "Searching, menus and the cart need no OK; before placing the order, show the cart in one short message: each item "
                 "with quantity and price, the total with fees, the delivery address and that payment is cash on delivery. Placing "
                 "the order asks the owner, and a placed order cannot be cancelled from here.")
    if any(item["id"] == "zepto" for item in enabled):
        line += (" Zepto orders go through the Zepto tools, on the owner's own Zepto account. Searching and the cart need no OK. First "
                 "list_saved_addresses, confirm which address, and select_saved_address: stock and prices depend on it. A price "
                 "written with ₹ is in rupees; a bare number field (price: 4700) is in paise, so that is ₹47. "
                 "This cart is separate from the one in the Zepto app. Ask how to pay from "
                 "get_payment_methods, then call that order tool with confirmOrder false for the bill, and show each item with "
                 "quantity and price, the total with fees, the address and the payment in one short message (and what to "
                 "add for free delivery, if the bill says). Then call it once with "
                 "confirmOrder true: that call asks the owner, so do not also ask for a yes in the chat. If it fails or times out, "
                 "look at list_order_history before anything else: never order twice. Give a payment link to the owner; never pay "
                 "it yourself.")
        if any(item["id"] == "swiggy_instamart" for item in enabled):
            line += " Groceries with no shop named: ask whether they want Instamart or Zepto."
    return line


def manage(request: dict) -> dict:
    if str(request.get("action") or "").startswith("odoo_"):
        if set(request) - {"operation", "action", "url", "database", "key", "key_until"}:
            raise ValueError("Unsupported connector request")
        from .native_odoo import manage as odoo_manage
        done = odoo_manage(request)
        return {**listing(), **done}
    if set(request) - {"operation", "action", "id", "label", "kind", "url", "command", "args", "env", "token", "clear_token", "enabled"}:
        raise ValueError("Unsupported connector request")
    action = request.get("action", "list")
    if action == "list":
        return listing()
    if action == "save":
        return save(request)
    if action == "remove":
        return remove(str(request.get("id") or ""))
    if action == "add_swiggy":
        return add_swiggy()
    if action == "add_zepto":
        return add_zepto()
    if action == "sign_in":
        return sign_in(str(request.get("id") or ""))
    if action == "toggle":
        return toggle(str(request.get("id") or ""), request.get("enabled") is True)
    raise ValueError("Unsupported connector action")
