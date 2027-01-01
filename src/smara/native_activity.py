"""What a background job is doing right now, in the owner's words: "Reading inv-203.pdf", "Opening gst.gov.in", "Saving GSTR-1.csv".

The task board shows this one line under each working job (native_goal_runtime writes it as the job's progress). It is made from
the step the engine started, by code: the tool and one argument that says what it acts on (a file name, a site, a person), never
a whole argument, a page's text or anything typed into a password field. A query string is dropped from an address, because it
can hold a token.
"""
from __future__ import annotations

import re
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

_SECRET = re.compile(r"pass(word|code)?|otp|\bpin\b|cvv|token|secret|api[_-]?key", re.I)

# Tool name -> (what it does, in the present tense; the argument keys that name what it acts on, first found wins)
TOOLS: dict[str, tuple[str, tuple[str, ...]]] = {
    "browser_navigate": ("Opening {}", ("url",)), "browser_open": ("Opening {}", ("url",)), "browser_tab_new": ("Opening {}", ("url",)),
    "browser_click": ("Clicking “{}”", ("element", "text", "name", "label")), "browser_type": ("Typing in “{}”", ("element", "field", "label")),
    "browser_fill": ("Filling in the form", ()), "browser_fill_form": ("Filling in the form", ()), "browser_select_option": ("Choosing “{}”", ("value", "values")),
    "browser_steps": ("Doing {} steps in the browser", ("steps",)), "browser_snapshot": ("Reading the page", ()), "browser_read": ("Reading the page", ()),
    "browser_download": ("Downloading {}", ("filename", "url")), "browser_upload": ("Uploading {}", ("paths", "path")),
    "computer_look": ("Looking at {}", ("app", "window")), "computer_act": ("Working in {}", ("app", "window")),
    "computer_steps": ("Doing {} steps in your app", ("steps",)), "computer_request_access": ("Asking to use {}", ("app", "apps")),
    "tally_read": ("Reading Tally", ()), "excel_save": ("Saving {}", ("path", "file")), "excel_read": ("Reading {}", ("path", "file")),
    "table_calc": ("Working out the figures in {}", ("path", "file", "paths")), "read_document": ("Reading {}", ("path", "file")),
    "edit_document": ("Editing {}", ("path", "file")), "make_pdf": ("Making {}", ("path", "output", "file")),
    "crm_send": ("Sending “{}”", ("template", "subject")), "crm_find": ("Looking up clients", ()), "crm_sweep": ("Checking the client book", ()),
    "crm_import": ("Reading {} into the client book", ("path",)), "team_delegate": ("Handing a job to {}", ("employee",)),
    "team_result": ("Reading a teammate's report", ()), "skill_read": ("Following the skill “{}”", ("name",)),
    "skill_save": ("Saving how this job is done", ()), "web_search": ("Searching the web for “{}”", ("query",)),
    "odoo_find": ("Looking up {} in Odoo", ("kind",)), "odoo_get": ("Reading an Odoo record", ()),
    "odoo_draft_bill": ("Saving a draft bill in Odoo", ()), "odoo_draft_invoice": ("Saving a draft invoice in Odoo", ()),
    "odoo_draft_purchase": ("Saving a draft purchase order in Odoo", ()), "odoo_draft_quote": ("Saving a draft quotation in Odoo", ()),
}
KINDS = {"commandExecution": "Running a command", "webSearch": "Searching the web", "webFetch": "Reading a web page", "imageView": "Looking at a screenshot",
         "fileChange": "Saving files", "browser": "Working in the browser", "collabAgentToolCall": "Working with a helper",
         "reasoning": "Thinking it through", "agentMessage": "Writing the answer", "contextCompaction": "Tidying its notes"}


def _short(value) -> str:
    """One argument as a few words: a file's name, a site's host and path, or the first words of a text."""
    if isinstance(value, list):
        return str(len(value)) if value and all(isinstance(v, dict) for v in value) else ", ".join(_short(v) for v in value[:3])
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return ""
    if re.match(r"https?://", text, re.I):
        parts = urlsplit(text)
        return ((parts.hostname or "") + (parts.path.rstrip("/") if parts.path not in ("", "/") else ""))[:60]
    if re.match(r"^([A-Za-z]:[\\/]|\\\\|/)", text) or re.search(r"\.[A-Za-z0-9]{2,5}$", text) and ("\\" in text or "/" in text):
        return PureWindowsPath(text).name[:60]
    return text[:60] + ("…" if len(text) > 60 else "")


def _argument(arguments: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        value = arguments.get(key)
        if value in (None, "", []):
            continue
        if _SECRET.search(key) or _SECRET.search(str(arguments.get("element") or "")) and key in ("text", "value"):
            return ""
        return _short(value)
    return ""


def step_line(item: dict, started: bool = True) -> str:
    """The line for one engine item when it starts. When it finishes, the model is thinking about the next step, and the line
    says so (a past-tense line would read as if the job were still doing it)."""
    if not started:
        return "Thinking about the next step"
    if item.get("type") in ("userMessage", "hookPrompt"):
        return ""                          # the job's own instructions going in: not a step the owner needs to see
    kind = str(item.get("type") or "")
    line = ""
    if kind == "mcpToolCall":
        tool = str(item.get("tool") or "")
        arguments = item.get("arguments") if isinstance(item.get("arguments"), dict) else {}
        words, keys = TOOLS.get(tool, ("", ()))
        if words:
            found = _argument(arguments, keys)
            line = words.format(found) if "{}" in words and found else re.sub(r"\s*[“\"]?\{\}[”\"]?", "", words).strip()
        else:
            found = _argument(arguments, ("path", "file", "url", "name", "query"))
            line = tool.replace("_", " ").strip().capitalize() + (f": {found}" if found else "")
    elif kind == "fileChange":
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        names = [PureWindowsPath(str(c.get("path") or "")).name for c in changes if isinstance(c, dict) and c.get("path")]
        line = ("Saving " + ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")) if names else KINDS[kind]
    elif kind == "webSearch" and item.get("query"):
        line = f"Searching the web for “{_short(item['query'])}”"
    elif kind == "webFetch" and item.get("url"):
        line = f"Reading {_short(item['url'])}"
    elif kind == "commandExecution":
        command = _short(re.sub(r"^\S*(powershell|pwsh|cmd)(\.exe)?\s+(-\w+\s+)*", "", str(item.get("command") or ""), flags=re.I))
        line = f"Running {command}" if command and not _SECRET.search(command) else KINDS[kind]
    else:
        line = KINDS.get(kind, "Working on the next step")
    return line[:160]
