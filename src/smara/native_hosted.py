"""Tasks from the owner's phone (WhatsApp/Telegram, through hosted Smara) run here, on the owner's own PC.

The background worker (``--native-goals``) runs this connector next to its goal loop. It uses the device token that
Smara's sign-in stored for the browser helper (``~/.smara-bridge/config.json``), so the PC only ever connects
out and only sees its own shop's tasks:

- ``/bridge/tasks/next``: a task the owner sent becomes a normal Smara goal in the current project, with the
  owner's active model, project-editing access and the PC's apps and browser;
- every approval that goal needs goes to the owner's chat as Allow / Deny, and a question it asks (such as a one-time
  code) is asked there too; the answers come back through ``/bridge/tasks/answers``;
- when the goal finishes, its summary goes back to the chat. Jobs it handed to employees ask for their approvals in the
  same chat, under their names, and the goal reports only after they have;
- files the owner sent in the chat come with the task and are saved here first (native_phone_inbox);
- files the owner asked to get are offered with the summary and uploaded only after they tap Send (native_phone_files).

Everything the owner sees on the PC (the goal, its activity and outputs) stays in Smara as usual."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

import httpx

from . import agent_audit, native_phone_files as phone_files, native_phone_inbox as inbox
from .native_codes import asks_for_code
from .native_goals import employee_name
from .native_phone_cleanup import clean_up, drop_stale_mentions

POLL_S = 20
CREDS_RETRY_S = 5
DONE = {"ready_for_review": "done", "completed": "done", "blocked": "failed", "stopped": "failed", "paused": "failed",
        "failed": "failed"}
# A phone task's work allowance. The goal budget counts request BYTES (a conservative upper bound). A browsing step carries
# the page, so real phone tasks measured about 170-190 KB a step: at 120 KB a step the "40 steps" ran out after 28, and the
# owner was asked "keep working?" every few minutes. A step is now budgeted at 200 KB, so the step count is what limits. When
# it runs out, the owner is asked on the phone whether to keep going (EXTRA more steps each time, at most EXTENSIONS times).
STEPS, STEP_BYTES, CYCLES = 50, 240_000, 8      # 13 Dec: browsing steps grow to ~280 KB each as the page history grows
EXTRA, EXTENSIONS = 25, 2
FREE_EXTENSIONS = 1       # the first time it runs out it simply carries on; only a job that is still not done after that asks
WRAP_STEPS = 10           # after the last extension: a few steps to write up what it found, no more browsing
TOKEN_CAP = 20_000_000    # the goal store's ceiling on a goal's total model input (native_goals.goal_spec); never extend past it
WRAP_BYTES = 2_500_000    # kept free under the ceiling for the write-up
WRAP_UP = ("Your work allowance is used up. Do not open, click or search anything more. Write your final answer NOW from "
           "what you have already found: the actual results (names, prices, times, numbers), one per line, and say plainly "
           "what you could not check. Then give your final checkpoint with that answer as the summary.")
BUDGET = "budget:"
OWN_WORDS = {"Stopped by user": "you stopped it in Smara on your PC", "Paused by user": "you paused it in Smara on your PC"}
CANCEL = "cancel:"               # the server's answer when the owner stopped the task from the chat
NOTE = "note:"                   # a change or addition the owner gave in the chat for a task already running here
FILES = "files:"                 # the owner's Send / Don't send for the files a finished task offered
UPLOAD_S = 180
# A question that is not for a code has no buttons that could answer it from a phone, so the task gets this instead of waiting.
DECIDE = ("The owner is on their phone and cannot answer this here. Decide it yourself from their request, choosing the option that "
          "changes, sends and spends nothing. This is NOT a yes to ordering, paying, sending or deleting anything. If only they can "
          "decide, stop there and put this question in your summary.")
ASK_CHARS = 960                  # an Allow/Deny card holds about 1,000 characters
SECRET_FIELD = re.compile(r"otp|one_?time|passw|passcode|secret|token|cvv|card_?num|api_?key|^(?:code|pin|pass)$", re.I)
SO_FAR = "What it has so far (Smara's checks were not completed):"
# The server puts at most this much of a result into the owner's chat message and silently drops the rest.
PHONE_CHARS = 3500
# A summary that points at text the phone never gets ("the list is in evidence below").
POINTS_ELSEWHERE = re.compile(r"\b(?:in|see) (?:the )?evidence\b|\bevidence below\b|\b(?:listed|shown|given|included|"
                              r"detailed|are|is) below\b", re.I)
TOOL_NOTE = re.compile(r"\bexit(?:ed)?(?: with)? code\b|^answered directly\b", re.I)


def missing_details(summary: str, evidence: list) -> str:
    """The checkpoint's recorded results, when the summary alone would leave the owner without them: it points at text
    that is not there, or it is one short paragraph while many results were recorded. Otherwise nothing, so a complete
    reply stays exactly as the model wrote it (including what the owner asked to leave out)."""
    lines = [str(e).strip() for e in evidence]
    lines = [e for e in lines if e and e not in summary and not TOOL_NOTE.search(e)]
    if not lines:
        return ""
    pointer = POINTS_ELSEWHERE.search(summary)
    if pointer and summary[pointer.end():].count("\n") >= 2:
        pointer = None                       # "the list is below:" followed by the list itself
    short_note = len(summary) < 600 and "\n" not in summary and len(lines) >= 8
    return "\n".join(lines) if pointer or short_note else ""


def swiggy_brands(session_id: str) -> list[str]:
    """'Powered by Swiggy' / 'Powered by Instamart' for each Swiggy service this job's chat used (the Swiggy MCP connector's rules: every place
    that shows its results says so, a phone message included). Read from the job's own engine record on this PC."""
    if not session_id or not re.fullmatch(r"[A-Za-z0-9-]{8,80}", session_id):
        return []
    from .native_runtime import runtime_home
    found: set[str] = set()
    try:
        for path in (runtime_home() / "sessions").rglob(f"*{session_id}.jsonl"):
            text = path.read_text(encoding="utf-8", errors="ignore")
            found |= {"Powered by Swiggy"} if "conn_swiggy_food" in text else set()
            found |= {"Powered by Instamart"} if "conn_swiggy_instamart" in text else set()
    except OSError:
        return []
    return sorted(found, key=lambda brand: brand != "Powered by Swiggy")


def phone_text(summary: str, files: str, workspace: str, goal_id: str) -> str:
    """The reply as it fits in one chat message. A longer one is saved whole on the PC, and the message says where."""
    if len(summary) + len(files) <= PHONE_CHARS:
        return summary + files
    saved = "\n\n(Cut to fit. The full result is in Smara under Goals.)"
    if workspace:
        try:
            path = Path(workspace) / f"phone-result-{goal_id[:8]}.txt"
            path.write_text(summary + files, encoding="utf-8-sig")
            saved = f"\n\n(Cut to fit. The full result is on your PC: {path})"
        except OSError:
            pass
    room = max(PHONE_CHARS - len(saved) - len(files), 500)
    head = summary[:room]
    if "\n" in head[room // 2:]:
        head = head[:head.rfind("\n")]       # end on a whole line
    return (head.rstrip() + files + saved)[:PHONE_CHARS]



def credentials() -> tuple[str, str] | None:
    """The hosted server and this PC's device token, or None while not signed in (or signed out by the server)."""
    from .hosted_login import _home, _refused_by_server
    try:
        cfg = json.loads((_home() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    token, server = str(cfg.get("token") or ""), str(cfg.get("server") or "").rstrip("/")
    if not token or not server.startswith("https://") or _refused_by_server(token):
        return None
    return server, token


def describe_tool(params: dict) -> str:
    """A tool approval in words the owner can decide on: what leaves the PC, where it goes, and what it is given."""
    message = str(params.get("message") or params.get("serverName") or "")
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    given = meta.get("tool_params") if isinstance(meta.get("tool_params"), dict) else {}
    named = re.search(r'tool "([\w.-]+)"', message)
    tool = named.group(1) if named else ""
    path = str(given.get("path") or "an unnamed file")[:300]
    if params.get("serverName") == "smara_readers" and tool == "image_analyze":
        from .native_documents import picture_route
        where = ("Sarvam, an outside AI service, with your Sarvam key (Sarvam may charge for this)" if picture_route() == "sarvam"
                 else "Smara's picture model (Gemma 4) through Smara's server")
        return (f"SEND A PICTURE from your PC to {where}, to read it: {path}\nThe whole picture is "
                "sent, including any names, numbers or other private details on it."
                + (f"\nQuestion asked about it: {str(given.get('question'))[:250]}" if given.get("question") else ""))
    if params.get("serverName") == "smara_readers" and tool == "document_ocr":
        return (f"UPLOAD A FILE from your PC to Sarvam, an outside AI service, to read its text: {path}\nThe whole document "
                "is sent, including any private details in it. Sarvam may charge for this.")
    if params.get("serverName") == "smara_docs" and tool == "file_replace":
        return (f"REPLACE your file {path} with the new version Smara made ({str(given.get('new_version') or 'unnamed')[:300]}).\n"
                "Your present file is kept as a copy, so you can ask Smara for it back.")
    from . import native_views
    plain = str(meta.get("smara_summary") or "") or native_views.describe(str(params.get("serverName") or ""), native_views.tool_of(params), given)
    if plain:                                          # the button or box and where it is, from what was on screen
        return ("do this on your PC:\n" + plain)[:ASK_CHARS]
    lines = ["use an app: " + message[:300]]
    if meta.get("tool_description"):
        lines.append("What it does: " + str(meta["tool_description"])[:300])
    shown = [f"{k}: {'(hidden)' if SECRET_FIELD.search(str(k)) else str(v)[:200]}" for k, v in given.items()]
    if shown:
        lines.append("With: " + "; ".join(shown))
    return "\n".join(lines)[:ASK_CHARS]


# A command word counts only on its own, not as part of a name such as ".reading-copy" or "notes.md".
DELETES = re.compile(r"(?<![\w.-])(remove-item|rm|del|erase|rmdir|rd|ri|clear-content|clear-recyclebin|shred|format-volume)(?![\w.-])|"
                     r"(?:\.|::)delete\(|\b(rmtree|unlink|rmsync|deletefile)\b", re.I)
CHANGES = re.compile(r"(?<![\w.-])(set-content|add-content|out-file|new-item|copy-item|move-item|rename-item|copy|cp|move|mv|ren|mkdir|md|set-itemproperty|new-itemproperty|stop-process|stop-service|start-service|start-process|taskkill|shutdown|restart-computer|invoke-expression|iex|install-module|msiexec|reg add)(?![\w.-])|>", re.I)
INTERNET = re.compile(r"\b(invoke-webrequest|invoke-restmethod|iwr|irm|curl|wget|start-bitstransfer|send-mailmessage|"
                      r"net\.webclient|httpclient)\b|https?://", re.I)
HIDDEN = re.compile(r"-e(?:nc(?:odedcommand)?)?\s+[A-Za-z0-9+/=]{16,}|frombase64string", re.I)
HARMLESS_REDIRECT = re.compile(r"\d?>\s*\$null|\d>&\d|->|=>", re.I)
FILE_NAME = re.compile(r"^[^<>:*?$(){}]{1,100}\.(pdf|docx?|xlsx?|pptx?|csv|txt|md|json|png|jpe?g|webp|zip|exe|msi|bat|ps1|py)$", re.I)


SPACED_ON = re.compile(r"\.(pdf|docx?|xlsx?|pptx?|csv|txt|md|json|png|jpe?g|webp|zip|exe|msi|bat|ps1|py)\s", re.I)


SHELL_GIVES = re.compile(r"""\s[-/]l?c(?:ommand)?\s+(["'])(.*)\1\s*$""", re.I | re.S)
QUOTED = re.compile(r""""([^"]*)"|'([^']*)'""")


def command_effects(command: str) -> str:
    """A command in words the owner can act on. It names what it recognises and never promises a command is harmless."""
    text = HARMLESS_REDIRECT.sub(" ", command)
    found = [words for pattern, words in ((DELETES, "DELETE files"), (CHANGES, "create or change things on your PC"),
                                          (INTERNET, "use the internet")) if pattern.search(text)]
    if HIDDEN.search(text):
        headline = "run a command on your PC with HIDDEN (encoded) contents. Deny it unless you know what it is."
    elif found:
        headline = "run a command on your PC that can " + ", and ".join(found) + "."
    else:
        headline = ("run a command on your PC. Smara recognised no delete, change or internet step in it, but it cannot "
                    "check every effect.")
    # What the shell itself is given: its own quotes are not part of any file's name. A name in quotes is one name, spaces and all.
    inner = SHELL_GIVES.search(command)
    given, names = (inner.group(2) if inner else command).replace('\\"', '"'), []

    def take(match):
        name = re.split(r"[\\/]", match.group(1) or match.group(2) or "")[-1]
        if not FILE_NAME.match(name):
            return match.group(0)
        if name not in names and name.lower() not in {"powershell.exe", "pwsh.exe", "cmd.exe"}:
            names.append(name)
        return " "

    for after_slash, run in re.findall(r'''([\\/]?)([^\\/"'|;=,]+)''', QUOTED.sub(take, given)):
        # Right after a folder separator, spaces belong to the file name; elsewhere they separate words.
        whole = after_slash and not SPACED_ON.search(run.strip())
        for piece in ([run.strip()] if whole else run.split()):
            if FILE_NAME.match(piece) and piece.lower() not in {"powershell.exe", "pwsh.exe", "cmd.exe"} and piece not in names:
                names.append(piece)
    return headline + (f"\nFiles it names: {', '.join(names[:6])}" if names else "")


def describe(method: str, params: dict) -> str:
    """One line the owner can decide on from their phone."""
    if method == "item/commandExecution/requestApproval":
        command = params.get("command")
        if isinstance(command, list):
            command = " ".join(str(c) for c in command)
        reason = str(params.get("reason") or "").strip()
        head = command_effects(str(command)) + (f"\nSmara's reason: {reason[:200]}" if reason else "")
        full = f"{head}\n\nFull command: {command}"
        return full if len(full) <= ASK_CHARS else full[:ASK_CHARS - 30] + "... (cut; see it on the PC)"
    if method == "item/fileChange/requestApproval":
        reason = str(params.get("reason") or "").strip()
        from .native_views import files_line
        files = files_line(params.get("smara_files"))
        return ("save these file changes: " + files if files else "change files in your project") + (f" ({reason[:400]})" if reason else "")
    if method == "item/permissions/requestApproval":
        wanted = ", ".join(sorted((params.get("permissions") or {}).keys())) or "more access"
        return f"use {wanted} for this task" + (f" ({str(params.get('reason'))[:300]})" if params.get("reason") else "")
    if method == "mcpServer/elicitation/request":
        return describe_tool(params)
    return "continue with a step that needs your OK"


PHONE_PROJECT = "Phone tasks"


def phone_project() -> str:
    """The project folder tasks from the phone run in (Documents/Smara phone tasks). A task there can still read and use
    the rest of the PC, but it never locks the owner's own project, so their Desktop chat keeps working while it runs.
    Created and registered once, with the browsing/tool options of the owner's current project; the owner's selected
    project stays selected."""
    from .native_management import manage, preferences
    root = Path.home() / "Documents" / "Smara phone tasks"
    root.mkdir(parents=True, exist_ok=True)
    prefs = preferences()
    known = next((p for p in prefs["projects"] if Path(p["workspace"]).resolve() == root.resolve()), None)
    if known:
        return known["workspace"]
    current = prefs.get("workspace") or ""
    source = next((p for p in prefs["projects"] if p["workspace"] == current), prefs["projects"][0] if prefs["projects"] else None)
    out = manage({"operation": "add_project", "workspace": str(root), "label": PHONE_PROJECT})
    workspace = out["preferences"]["workspace"]
    # The owner's own options, but always with tools and the browser: a phone task is useless without them (any public
    # site; local and private addresses stay closed, and every step that changes a page still asks on the phone).
    options = {"tools_enabled": True, "workers_enabled": False, **((source or {}).get("options") or {})}
    options["tools_enabled"] = True
    options["browser_origins"] = options.get("browser_origins") or ["*"]
    manage({"operation": "save_project_options", "workspace": workspace, "options": options})
    if current:
        manage({"operation": "select_project", "workspace": current})
    return workspace


def questions(params: dict) -> list[dict]:
    return [q for q in (params.get("questions") or []) if isinstance(q, dict) and isinstance(q.get("id"), str)]


class HostedConnector:
    def __init__(self, store, http: httpx.Client, server: str, token: str):
        self.store, self.http, self.server = store, http, server
        self.headers = {"Authorization": f"Bearer {token}"}

    def post(self, path: str, body: dict | None = None, timeout: float = 15) -> dict:
        reply = self.http.post(self.server + path, json=body or {}, headers=self.headers, timeout=timeout)
        if reply.status_code == 401:
            raise PermissionError("signed out")
        reply.raise_for_status()
        return reply.json()

    def get(self, path: str, timeout: float = 120) -> bytes:
        reply = self.http.get(self.server + path, headers=self.headers, timeout=timeout)
        if reply.status_code == 401:
            raise PermissionError("signed out")
        reply.raise_for_status()
        return reply.content

    # ---- tasks in
    def defaults(self) -> dict | None:
        from .native_profiles import load_profiles
        profiles, active, _ = load_profiles()
        if not any(p.get("id") == active for p in profiles):
            return None
        return {"workspace": phone_project(), "profile_id": active}

    def pick_up(self, wait: int = POLL_S) -> bool:
        # files=1: this PC can send files; notes=1: a follow-up from the chat goes into the running task (see apply_answers);
        # inbox=1: files the owner sent in the chat come with the task, and this PC downloads them
        got = self.post(f"/bridge/tasks/next?wait={wait}&files=1&notes=1&inbox=1", timeout=wait + 15)
        if not got.get("task_id"):
            return False
        task_id, task = got["task_id"], got["task"]
        config = self.defaults()
        if config is None:
            self.post(f"/bridge/tasks/{task_id}/result", {"state": "failed", "summary":
                "Smara has no project folder or model chosen yet. Open Smara, pick a project and a model "
                "(\"Smara (included)\" works), then ask again."})
            return True
        identity = uuid.uuid5(uuid.NAMESPACE_URL, f"smara-hosted:{task_id}").hex
        from .native_goals import operate
        to_phone = phone_files.instruction(phone_files.outbox(config["workspace"], identity))
        try:
            here = inbox.told(inbox.fetch(self.get, task_id, got.get("chat_files") or [], inbox.folder(config["workspace"], identity)))
        except PermissionError:
            raise                                    # signed out: the worker handles that
        except (ValueError, OSError) as err:
            self.post(f"/bridge/tasks/{task_id}/result", {"state": "failed", "summary": "Your PC could not get the files you sent in "
                      f"the chat ({err}), so it did not start. Please ask again."})
            return True
        if here:
            task = f"{task}\n\n{here}"
        from .native_connectors import shop_line
        if shop := shop_line(task):
            task = f"{task}\n\n{shop}"
        try:
            operate({**config, "action": "create", "identity": identity, "task_kind": "general", "sandbox": "workspace-write",
                     "use_apps": True, "from_phone": True, "max_cycles": CYCLES, "max_requests": STEPS, "max_token_estimate": STEPS * STEP_BYTES,
                     "objective": f"{task}\n\n(Sent by the owner from their phone. Do it on this PC by yourself. If a site needs "
                                  "a login, use browser_login (the owner's saved login for that site). If it asks for a one-time "
                                  "code, press the button that sends it, then ask the owner at once with request_user_input: ONE "
                                  "question that says 'OTP' and names the site. It reaches their phone and you get the code as the "
                                  "answer. Then browser_observe, and browser_fill_code with it. Never guess a code, and never use "
                                  "one written in this request or in notes: those are old. Do not go on with other work while a "
                                  "code is awaited. A captcha or a payment is the owner's: use browser_handoff and say so. Save any "
                                  "file you make in this project folder. In your final JSON checkpoint, \"summary\" is the whole "
                                  "reply the owner reads on their phone: put the actual result in it (the list itself, the "
                                  "numbers, the answer; one item per line, under 3000 characters; more goes into a file here), "
                                  "not a description of your work, then where any file is. To find a file by name, search "
                                  "Downloads, Desktop and Documents first (top level, then deeper), matching the words of the "
                                  "name with anything between them: a name given with spaces is often written with hyphens or "
                                  "underscores. Search the rest of the user folder only if that finds nothing, and never "
                                  "AppData. In a document you make, do not add a business, person or brand name (in a title, "
                                  "heading, footer or file name) unless it is in this request or in the source file; use a "
                                  "plain title such as \"Dues summary\". Put any picture you make only to read a document (page pictures, crops) under "
                                  "pdf-previews/. Those pictures, and copies made only for reading, are removed after the "
                                  "task by Smara itself: do not delete them yourself (that would ask the owner for an "
                                  "approval) and do not say they are saved. The owner never sees evidence, plan "
                                  "or completed_steps, so never point to them. Leave out of the reply whatever the owner asked "
                                  f"you not to include. {inbox.NOT_HERE} {to_phone})",
                     "success_criteria": "The owner's request is done on this PC, or it is clear exactly what blocked it."},
                    store=self.store)
        except ValueError as err:
            self.post(f"/bridge/tasks/{task_id}/result", {"state": "failed", "summary": f"Smara could not start it: {err}"})
            return True
        with self.store.connect() as db:
            mapping = self.store.meta(db, "hosted_tasks", {})
            mapping[identity] = task_id
            self.store.set_meta(db, "hosted_tasks", mapping)
        self.post(f"/bridge/tasks/{task_id}/started", {"goal_id": identity})
        return True

    # ---- what the goals ask and finish with goes out
    def relay(self) -> None:
        with self.store.connect() as db:
            cursor = self.store.meta(db, "hosted_event_cursor", 0)
            rows = db.execute("SELECT * FROM goal_events WHERE seq>? ORDER BY seq LIMIT 100", (cursor,)).fetchall()
        for row in rows:
            # Read for each event: once a task has reported, nothing more may be asked under it.
            with self.store.connect() as db:
                mapping = self.store.meta(db, "hosted_tasks", {})
                task_id = next((mapping[g] for g in self.store.lineage(row["goal_id"], db) if g in mapping), None)
            if task_id:
                body = json.loads(row["body"])
                if row["kind"] == "awaiting_approval" and body.get("request_id"):
                    self.ask(task_id, row["goal_id"], body["request_id"])
                elif row["kind"] == "paused" and self.out_of_allowance(row["goal_id"]):
                    self.ask_for_more(task_id, row["goal_id"])
                elif row["kind"] in DONE and row["goal_id"] in mapping:   # a handed-over job reports to its task, not the phone
                    self.finish(task_id, row["goal_id"], row["kind"], body)
            with self.store.connect() as db:          # one event at a time, so a crash repeats at most one (the server ignores repeats)
                self.store.set_meta(db, "hosted_event_cursor", row["seq"])

    def card(self, goal_id: str, text: str) -> str:
        """A question as the phone shows it, naming the employee when it comes from a job handed to one."""
        spec = (self.store.get(goal_id) or {}).get("spec") or {}
        if not spec.get("parent"):
            return text
        text = f"({employee_name(spec)}'s job) {text}"
        return text if len(text) <= ASK_CHARS else text[:ASK_CHARS - 30] + "... (cut; see it on the PC)"

    def ask(self, task_id: str, goal_id: str, request_id: str) -> None:
        with self.store.connect() as db:
            req = db.execute("SELECT method, params FROM goal_requests WHERE id=? AND goal_id=?", (request_id, goal_id)).fetchone()
        if req is None:
            return
        params = json.loads(req["params"])
        if req["method"] == "item/tool/requestUserInput":
            asked = " / ".join(str(q.get("question") or q.get("header") or "") for q in questions(params))[:900]
            if not (asks_for_code(asked) and len(questions(params)) == 1):
                self.reply(goal_id, request_id, params, DECIDE)
                return
            self.post(f"/bridge/tasks/{task_id}/ask", {"request_id": request_id, "kind": "otp", "summary": self.card(goal_id, asked)})
            return
        self.post(f"/bridge/tasks/{task_id}/ask", {"request_id": request_id, "summary": self.card(goal_id, describe(req["method"], params))})

    def reply(self, goal_id: str, request_id: str, params: dict, words: str) -> bool:
        """Answer a question the task asked. False when it was answered meanwhile (on the PC, or the task moved on)."""
        try:
            self.store.respond(goal_id, request_id, answers={q["id"]: {"answers": [words]} for q in questions(params)})
        except ValueError:
            return False
        return True

    # ---- a task that used up its work allowance asks the owner whether to keep going
    def out_of_allowance(self, goal_id: str) -> bool:
        goal = self.store.get(goal_id) or {}
        with self.store.connect() as db:
            return self.store.out_of_allowance(db, goal)

    def ask_for_more(self, task_id: str, goal_id: str) -> None:
        with self.store.connect() as db:
            asked = self.store.meta(db, "hosted_extensions", {})
            n = int(asked.get(goal_id, 0))
            if n < EXTENSIONS:
                asked[goal_id] = n + 1
                self.store.set_meta(db, "hosted_extensions", asked)
        goal = self.store.get(goal_id) or {}
        if n >= EXTENSIONS or TOKEN_CAP - goal.get("token_estimate", 0) < WRAP_BYTES + EXTRA * STEP_BYTES // 2:
            if self.wrap_up(goal_id, goal):
                return                                 # it writes up what it found; the result reaches the phone as usual
            self.give_up(task_id, goal_id, f"it used all its work ({goal.get('requests', 0)} model steps) without finishing")
            return
        if n < FREE_EXTENSIONS and not (goal.get("checkpoint") or {}).get("last_answer"):     # an answer it already has is shown at once
            try:
                self.more(goal_id, True, task_id)
                return
            except ValueError:
                pass                                   # the round is still closing: ask, as before
        text = ("Keep going? It has worked on this for a while, is not finished, and has written down what it found so far. "
                "Allow carries on from those notes; Deny stops it here and sends what it has.")
        checkpoint = goal.get("checkpoint") or {}
        so_far = str(checkpoint.get("last_answer") or (checkpoint.get("summary") if checkpoint.get("notes") else "") or "").strip()
        if so_far:
            block = f"\n\n{SO_FAR}\n{so_far}"
            text += block if len(text) + len(block) <= ASK_CHARS else block[:ASK_CHARS - len(text) - 30] + "... (Deny sends it all)"
        self.post(f"/bridge/tasks/{task_id}/ask", {"request_id": f"{BUDGET}{goal_id}:{n + 1}", "summary": self.card(goal_id, text)})

    def wrap_up(self, goal_id: str, goal: dict) -> bool:
        """Once, when the last extension is used up: tell the task to stop working and answer with what it has, and give it
        a few steps for that. 13 Dec 2026: a cinema search ended after 71 steps with nothing sent, though it had found halls
        and prices. False when it already had its wrap-up (then it stops)."""
        with self.store.connect() as db:
            wrapped = self.store.meta(db, "hosted_wrapped", [])
            if goal_id in wrapped:
                return False
            self.store.set_meta(db, "hosted_wrapped", (wrapped + [goal_id])[-200:])
        spec = goal.get("spec") or {}
        if TOKEN_CAP - goal.get("token_estimate", 0) < 300_000:
            return False                               # not even one more model step fits
        try:
            self.store.action({"action": "feedback", "id": goal_id, "text": WRAP_UP, "feedback_id": f"wrap-{goal_id}"})
            self.store.action({"action": "extend", "id": goal_id,
                               "max_requests": max(spec.get("max_requests", STEPS), goal.get("requests", 0)) + WRAP_STEPS,
                               "max_token_estimate": min(TOKEN_CAP, goal.get("token_estimate", 0) + WRAP_BYTES),
                               "max_cycles": max(spec.get("max_cycles", CYCLES), goal.get("cycles", 0)) + 1})
            self.store.action({"action": "resume", "id": goal_id})
        except ValueError:
            return False
        return True

    def more(self, goal_id: str, allow: bool, task_id: str) -> None:
        if not allow:
            self.give_up(task_id, goal_id, "you chose to stop it when it ran out of work allowance")
            return
        goal = self.store.get(goal_id) or {}
        spec = goal.get("spec") or {}
        if goal.get("state") != "paused":
            return                                     # already resumed (a repeat answer) or finished meanwhile
        room = (spec.get("max_requests", 0) - goal.get("requests", 0) >= EXTRA // 2
                and spec.get("max_token_estimate", 0) - goal.get("token_estimate", 0) >= EXTRA // 2 * STEP_BYTES
                and spec.get("max_cycles", 0) > goal.get("cycles", 0))
        if not room:                                   # on a retry the limits may already be extended
            self.store.action({"action": "extend", "id": goal_id,
                               "max_requests": max(spec.get("max_requests", STEPS), goal.get("requests", 0)) + EXTRA,
                               "max_token_estimate": min(TOKEN_CAP - WRAP_BYTES, max(spec.get("max_token_estimate", 0), goal.get("token_estimate", 0)) + EXTRA * STEP_BYTES),
                               "max_cycles": max(spec.get("max_cycles", CYCLES), goal.get("cycles", 0)) + 2})
        self.store.action({"action": "resume", "id": goal_id})

    def add_note(self, goal_id: str, request_id: str, text: str) -> None:
        """The owner's follow-up goes to the running task as guidance, read at its next step. A task that already finished
        cannot take it (the server then has its result, and the owner asks again)."""
        if not text.strip():
            return
        # It is waiting for a code: what the owner wrote instead ("I typed it myself", "no SMS came") is the answer. As guidance
        # it would only be read after the code, which would never come.
        with self.store.connect() as db:
            waiting = db.execute("SELECT id, params FROM goal_requests WHERE goal_id=? AND state='pending' AND method='item/tool/requestUserInput' "
                                 "ORDER BY created DESC LIMIT 1", (goal_id,)).fetchone()
        if waiting and self.reply(goal_id, waiting["id"], json.loads(waiting["params"]), "The owner gave no code here. They wrote instead: "
                                  + text.strip()[:8000] + "\n(Look at the page again first. Ask for a code again only if the page still needs one.)"):
            return
        try:
            self.store.action({"action": "feedback", "id": goal_id, "feedback_id": request_id, "text": "From the owner's chat: " + text.strip()})
        except ValueError:
            pass

    def more_files(self, task_id: str, goal_id: str) -> str:
        """Files that came with a follow-up: downloaded before the running task reads the words about them."""
        workspace = str(((self.store.get(goal_id) or {}).get("spec") or {}).get("workspace") or "")
        if not workspace:
            return ""
        try:
            listed = json.loads(self.get(f"/bridge/tasks/{task_id}/chat-files", timeout=20) or b"{}").get("files") or []
            return inbox.told(inbox.fetch(self.get, task_id, listed, inbox.folder(workspace, goal_id), only_new=True))
        except PermissionError:
            raise
        except httpx.HTTPStatusError:
            return ""                                # an older server has no such list; a finished task has none to give
        except (ValueError, OSError, httpx.HTTPError) as err:
            return f"The files the owner sent with this could not be downloaded ({err}). Do not search for them; say so."

    def cancel(self, task_id: str, goal_id: str) -> None:
        """The owner said stop in the chat: the task and every job it handed over stop now, on this PC too. The server has
        already told the owner, so the closing report is only bookkeeping (it is not sent to the chat again)."""
        self.pause_unfinished_jobs(goal_id)
        try:
            self.store.action({"action": "stop", "id": goal_id})
        except ValueError:
            pass                                       # already ended
        self.finish(task_id, goal_id, "stopped", {}, stopped="you stopped it from your phone")

    def give_up(self, task_id: str, goal_id: str, reason: str) -> None:
        """No more work for this task. An employee's job just stops, and the task that handed it over reports that."""
        if not ((self.store.get(goal_id) or {}).get("spec") or {}).get("parent"):
            self.finish(task_id, goal_id, "paused", {}, stopped=reason)
            return
        self.store.action({"action": "stop", "id": goal_id})
        with self.store.connect() as db:
            db.execute("UPDATE goals SET detail=? WHERE id=? AND state='stopped'", ("Stopped because " + reason, goal_id))

    def pause_unfinished_jobs(self, goal_id: str) -> list[str]:
        """When a phone task ends without success, jobs still going could ask nobody on the phone: pause them (the owner
        can resume them on the PC) and say whose they are."""
        names, waiting = [], [goal_id]
        while waiting:
            with self.store.connect() as db:
                jobs = self.store.handed_over(db, waiting.pop())
            for job in jobs:
                waiting.append(job["id"])
                if job["state"] in ("queued", "running", "awaiting_approval"):
                    self.store.action({"action": "pause", "id": job["id"]})
                    with self.store.connect() as db:
                        db.execute("UPDATE goals SET detail='Paused: the phone task it came from has ended' WHERE id=? AND state='paused'",
                                   (job["id"],))
                    names.append(employee_name(job["spec"]))
        return list(dict.fromkeys(names))

    def finish(self, task_id: str, goal_id: str, state: str, body: dict, stopped: str = "") -> None:
        goal = self.store.get(goal_id) or {}
        checkpoint = goal.get("checkpoint") or {}
        summary = str(checkpoint.get("summary") or body.get("summary") or goal.get("detail") or "").strip()
        # The task decided the rest is the owner's (approve a draft, sign in, pay): its answer is a result, not a failure.
        # 17 Dec 2026: a finished Gmail draft reached the phone as "Your PC could not finish this".
        needs_owner = (state == "blocked" and not stopped and checkpoint.get("decision") == "blocked" and bool(summary)
                       and not summary.startswith("Cycle interrupted"))
        if needs_owner:
            state = "ready_for_review"
            step = str(checkpoint.get("next_step") or "").strip()
            if step and step[:60] not in summary:
                summary += f"\n\nWhat you need to do: {step}"
        if DONE[state] == "failed" and (stopped or not summary or summary.startswith("Cycle interrupted") or summary in OWN_WORDS):
            # The runtime's own wording ("Cycle interrupted before the final checkpoint ...") means nothing on a phone.
            reason = stopped or OWN_WORDS.get(str(goal.get("detail") or "").strip(), "") or \
                str(goal.get("detail") or "it stopped before finishing").strip()
            known = "" if summary.startswith("Cycle interrupted") or summary in OWN_WORDS else summary
            earlier = str(checkpoint.get("last_answer") or "").strip()
            so_far = f"\n\n{SO_FAR}\n{earlier}" if not known and earlier else (f"\n\nSo far: {known}" if known else "")
            summary = (f"It stopped because {reason}." + so_far +
                       "\n\nThe steps it took are in Smara (Goals) on your PC. Ask again with a narrower request if needed.")
        if DONE[state] == "done":
            details = missing_details(summary, checkpoint.get("evidence") or [])
            if details:
                summary += "\n\n" + details
        spec = goal.get("spec") or {}
        workspace = str(spec.get("workspace") or "")
        box = phone_files.outbox(workspace, goal_id) if workspace else None
        offers, left_out = phone_files.collect(box) if box and DONE[state] == "done" else ([], [])
        try:
            owner_words = str(spec.get("objective") or "").split("\n\n(Sent by the owner")[0]
            removed = clean_up(workspace, goal.get("created") or 0, owner_words)
        except OSError:
            removed = []                      # a file in use must never stop the result from reaching the owner
        summary = drop_stale_mentions(summary, removed)
        outputs = [str(o) for o in checkpoint.get("outputs") or []
                   if str(o) not in removed and not str(o).replace("\\", "/").startswith(phone_files.OUTBOX + "/")]
        files = "\n\nFiles on your PC: " + ", ".join(outputs[:10]) if outputs else ""
        if removed:
            files += ("\n\nI removed the temporary copies and page pictures made for this task. Your originals were not "
                      "touched.")
        if left_out:
            files += "\n\nNot offered for sending: " + "; ".join(left_out[:5])[:500]
        if DONE[state] == "failed":
            paused = self.pause_unfinished_jobs(goal_id)
            if paused:
                files += f"\n\nNot finished, now paused on your PC: the job of {', '.join(paused)}."
        brands = [b for b in swiggy_brands(str(goal.get("session_id") or "")) if b not in summary]
        if brands:
            summary += "\n\n" + " · ".join(brands)
        reply = phone_text(summary, files, workspace, goal_id)
        report = {"state": DONE[state], "summary": reply, **({"needs_owner": True} if needs_owner else {})}
        if offers:            # saved before it is sent: the owner's tap must find it even if this PC restarts meanwhile
            self.save_offer(task_id, {"folder": str(box), "files": offers, "at": time.time()})
            report["files"] = offers
        got = self.post(f"/bridge/tasks/{task_id}/result", report)
        if offers and not got.get("files_offered"):
            self.save_offer(task_id, None)        # nothing was asked in the chat, so nothing will ever be uploaded
        if box and (not offers or not got.get("files_offered")):
            phone_files.discard(box)
        with self.store.connect() as db:
            mapping = self.store.meta(db, "hosted_tasks", {})
            mapping.pop(goal_id, None)
            self.store.set_meta(db, "hosted_tasks", mapping)
            asked = self.store.meta(db, "hosted_extensions", {})
            if asked.pop(goal_id, None) is not None:
                self.store.set_meta(db, "hosted_extensions", asked)

    # ---- files the owner asked to get: nothing leaves the PC until they tap Send
    def offers(self) -> dict:
        with self.store.connect() as db:
            return self.store.meta(db, "hosted_files", {})

    def save_offer(self, task_id: str, offer: dict | None) -> None:
        with self.store.connect() as db:
            kept = self.store.meta(db, "hosted_files", {})
            if offer is None:
                kept.pop(task_id, None)
            else:
                kept[task_id] = offer
            self.store.set_meta(db, "hosted_files", kept)

    def file_answer(self, task_id: str, allow: bool) -> None:
        offer = self.offers().get(task_id)
        if offer is None:
            if allow:         # say so instead of leaving them waiting
                self.report_unsent(task_id, 0, "this PC no longer has that request. Ask for the file again")
            return
        if allow:
            self.save_offer(task_id, {**offer, "approved": True})
            return
        for item in offer["files"]:
            self.audit_file(task_id, offer, item, "not sent: the owner chose Don't send", "denied")
        self.save_offer(task_id, None)
        phone_files.discard(Path(offer["folder"]))

    def audit_file(self, task_id: str, offer: dict, item: dict, outcome: str, approval: str = "owner") -> None:
        agent_audit.record("desktop", "file", "send_to_phone", task=task_id, target=str(Path(offer["folder"]) / item["name"]),
                           detail={"bytes": item["size"]}, outcome=outcome, approval=approval)

    def report_unsent(self, task_id: str, index: int, reason: str) -> bool:
        """Tell the owner a file did not go. False when the server could not be reached, so it is tried again."""
        try:
            self.post(f"/bridge/tasks/{task_id}/files/{index}/failed", {"reason": reason})
        except httpx.HTTPStatusError as err:
            return err.response.status_code < 500
        except httpx.HTTPError:
            return False
        return True

    def upload(self, task_id: str, index: int, data: bytes) -> tuple[str, str]:
        """('sent' | 'refused' | 'retry', why). 'refused' with no reason means the server has already told the owner."""
        try:
            reply = self.http.post(f"{self.server}/bridge/tasks/{task_id}/files/{index}", content=data, timeout=UPLOAD_S,
                                   headers={**self.headers, "Content-Type": "application/octet-stream"})
        except httpx.HTTPError:
            return "retry", "this PC could not reach Smara"
        if reply.status_code == 401:
            raise PermissionError("signed out")
        if reply.status_code == 409 or reply.status_code >= 500:
            return "retry", "Smara could not pass it to your chat"
        if reply.status_code == 410:
            return "refused", "your PC was not on within a day of your tap. Ask for the file again"
        if reply.status_code != 200:
            return "refused", f"Smara did not accept it (error {reply.status_code})"
        return ("sent", "") if reply.json().get("sent") else ("refused", "")

    def send_files(self) -> None:
        for task_id, offer in self.offers().items():
            if time.time() - offer["at"] > 2 * (phone_files.OFFER_HOURS + 1) * 3600:
                for item in offer["files"]:
                    if offer.get("approved") and not item.get("done"):
                        self.audit_file(task_id, offer, item, "not sent: gave up after two days")
                self.save_offer(task_id, None)
                phone_files.discard(Path(offer["folder"]))
                continue
            if not offer.get("approved"):
                if time.time() - offer["at"] > (phone_files.OFFER_HOURS + 1) * 3600:
                    self.save_offer(task_id, None)        # never answered: the chat offer has lapsed too
                    phone_files.discard(Path(offer["folder"]))
                continue
            if offer.get("next", 0) > time.time():
                continue
            for index, item in enumerate(offer["files"]):
                if item.get("done"):
                    continue
                data = phone_files.read_if_same(Path(offer["folder"]) / item["name"], item["size"], item["sha256"])
                if data is None:
                    how, why = "refused", "the file was changed or removed on your PC after you were asked"
                elif offer.get("tries", 0) >= phone_files.TRIES:
                    how, why = "refused", offer.get("why") or "it did not go through after several tries"
                else:
                    how, why = self.upload(task_id, index, data)
                if how == "refused" and why and not self.report_unsent(task_id, index, why):
                    how = "retry"
                if how == "retry":
                    tries = offer.get("tries", 0) + 1
                    offer.update(tries=tries, why=why, next=time.time() + min(300, 15 * 2 ** min(tries, 5)))
                    self.save_offer(task_id, offer)
                    break
                item["done"] = True
                offer.update(tries=0, why="")
                self.audit_file(task_id, offer, item, "sent to the owner's chat" if how == "sent" else
                                f"not sent: {why or 'refused by Smara'}")
                self.save_offer(task_id, offer)
            if all(item.get("done") for item in offer["files"]):
                self.save_offer(task_id, None)
                phone_files.discard(Path(offer["folder"]))

    # ---- the owner's answers come in
    def apply_answers(self) -> int:
        got = self.post("/bridge/tasks/answers").get("answers") or []
        with self.store.connect() as db:
            reverse = {t: g for g, t in self.store.meta(db, "hosted_tasks", {}).items()}
        with self.store.connect() as db:
            waiting = self.store.meta(db, "hosted_more_pending", [])      # "keep going" answers whose goal was still stopping
        got = waiting + got
        later = []
        for a in got:
            if str(a.get("request_id") or "").startswith(FILES):    # the task is over; this is only about its files
                self.file_answer(a["task_id"], a.get("answer") == "allow")
                continue
            root_id = reverse.get(a["task_id"])
            if not root_id:
                continue
            if str(a.get("request_id") or "").startswith(CANCEL):    # the owner stopped the whole task from the chat
                self.cancel(a["task_id"], root_id)
                continue
            if str(a.get("request_id") or "").startswith(NOTE):      # the owner added to the task from the chat
                self.add_note(root_id, a["request_id"], "\n\n".join(filter(None, [str(a.get("answer") or ""), self.more_files(a["task_id"], root_id)])))
                continue
            # The answer may belong to a job the phone task handed over; it must be one of this task's own.
            request_id = str(a.get("request_id") or "")
            if request_id.startswith(BUDGET):
                goal_id = request_id[len(BUDGET):].rsplit(":", 1)[0]
            else:
                with self.store.connect() as db:
                    asked = db.execute("SELECT goal_id FROM goal_requests WHERE id=?", (request_id,)).fetchone()
                goal_id = asked["goal_id"] if asked else root_id
            if root_id not in self.store.lineage(goal_id):
                continue
            try:
                if request_id.startswith(BUDGET):
                    try:
                        self.more(goal_id, a.get("answer") == "allow", a["task_id"])
                    except ValueError:
                        if a.get("tries", 0) < 30:                         # the cycle still holds its lease: try next round
                            later.append({**a, "tries": a.get("tries", 0) + 1})
                    continue
                if a["kind"] == "otp":
                    with self.store.connect() as db:
                        req = db.execute("SELECT params FROM goal_requests WHERE id=?", (a["request_id"],)).fetchone()
                    qs = questions(json.loads(req["params"])) if req else []
                    if len(qs) == 1:
                        self.store.respond(goal_id, a["request_id"], answers={qs[0]["id"]: {"answers": [a["answer"] or ""]}})
                else:
                    with self.store.connect() as db:
                        req = db.execute("SELECT method FROM goal_requests WHERE id=?", (a["request_id"],)).fetchone()
                    if req and req["method"] == "item/tool/requestUserInput":
                        continue                       # Allow here means "I will answer it on the PC": nothing to send
                    self.store.respond(goal_id, a["request_id"], allow=a["answer"] == "allow")
            except ValueError:
                pass                                   # already answered on the PC, or expired: the first answer wins
        with self.store.connect() as db:
            self.store.set_meta(db, "hosted_more_pending", later)
        return len(got) - len(waiting)


OVERVIEW_EVERY_S = 60


def link_status(**fields) -> None:
    """status.json in the sign-in folder: what Smara shows as "Hosted: connected / offline / paused", and the server's
    refusal of a token (read by hosted_login). This worker is the PC's only link to hosted Smara, so it writes it; the old
    browser helper no longer runs. Never holds the token."""
    from .hosted_login import _home
    path = _home() / "status.json"
    try:
        cur = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError):
        cur = {}
    cur.update(fields)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cur), encoding="utf-8")
    except OSError:
        pass


def paused_by_owner() -> bool:
    """The owner pressed Pause in Smara: no new phone task starts until Resume (answers and results still flow)."""
    from .hosted_login import _home
    return (_home() / "paused").exists()


def token_tag(token: str) -> str:
    import hashlib
    return hashlib.sha256(str(token).encode()).hexdigest()[:16]


def refresh_overview(connector, last: float) -> float:
    """The account's numbers Smara shows, at most once a minute; a failure keeps the last copy."""
    if time.time() - last < OVERVIEW_EVERY_S:
        return last
    from .hosted_login import _home
    try:
        reply = connector.http.get(connector.server + "/bridge/overview", headers=connector.headers, timeout=10)
        if reply.status_code == 200:
            (_home() / "overview.json").write_text(json.dumps({**reply.json(), "fetched_at": time.time()}), encoding="utf-8")
    except (httpx.HTTPError, ValueError, OSError):
        pass
    return time.time()


def run_connector(store, stop) -> None:
    """Started by the background worker. Waits quietly while the PC is not signed in."""
    while not stop.is_set():
        creds = credentials()
        if creds is None:
            stop.wait(CREDS_RETRY_S)
            continue
        server, token = creds
        try:
            with httpx.Client(timeout=httpx.Timeout(POLL_S + 15, connect=10), follow_redirects=False) as http:
                connector = HostedConnector(store, http, server, token)
                overview_at = 0.0
                from .native_pc_schedule import Sender
                schedule = Sender()
                while not stop.is_set() and credentials() == creds:
                    connector.relay()
                    connector.apply_answers()
                    connector.send_files()
                    if paused_by_owner():           # answers above still reach the server, which keeps the PC shown as on
                        stop.wait(5)
                    else:
                        connector.pick_up(wait=5)
                    overview_at = refresh_overview(connector, overview_at)
                    schedule.maybe_send(connector, store)
                    link_status(online=True, last_poll_at=time.time(), signed_out=False, link="desktop")
                    with store.connect() as db:
                        store.set_meta(db, "hosted_health", {"status": "connected", "last_poll": time.time()})
        except PermissionError:
            link_status(online=False, signed_out=True, signed_out_for=token_tag(token))
            with store.connect() as db:
                store.set_meta(db, "hosted_health", {"status": "signed_out", "detail": "Sign in to your Smara account."})
            stop.wait(30)
        except (httpx.HTTPError, OSError, ValueError, RuntimeError):
            with store.connect() as db:
                store.set_meta(db, "hosted_health", {"status": "unavailable", "detail": "Smara could not be reached; retrying."})
            stop.wait(5)
