"""Which steps of the PC agent need the owner's OK, and which do not (see docs/ASK_POLICY.md).

The owner's rule (15 Dec 2026): the permission safety was too much. The line stays per-step approval for outward or irreversible
steps only: sending, paying, posting, deleting files the owner did not make, signing in, and anything that gives a code or a card
number away. Looking at the PC or opening an app is neither, so it runs without a card.

Code decides this, never the model, and only in the owner's "Auto" mode (``normal``): "Ask every step" keeps asking about
everything and "Look only" keeps refusing every change. A command this module cannot read with confidence is NOT approved here: it
goes to the owner as before. The judgement looks only at the command's own text, never at anything a page, a file or a tool printed.

What is judged here is a command the engine has already stopped on (it wants to leave the sandbox, which also lifts the sandbox's
block on key and credential folders). So each rule is about what such a command could do outside the sandbox: read secrets, change
or delete something, start a program, or use the internet.
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

VERBS = ("Add Approve Assert Backup Block Checkpoint Clear Close Compare Complete Compress Confirm Connect Convert ConvertFrom ConvertTo "
         "Copy Debug Deny Disable Disconnect Dismount Edit Enable Enter Exit Expand Export Find Format Get Grant Group Hide Import Initialize "
         "Install Invoke Join Limit Lock Measure Merge Mount Move New Open Out Ping Pop Protect Publish Push Read Receive Redo Register Remove "
         "Rename Repair Request Reset Resize Resolve Restart Restore Resume Revoke Save Search Select Send Set Show Skip Split Start Step Stop "
         "Sort Submit Suspend Switch Sync Test Trace Unblock Undo Uninstall Unlock Unprotect Unpublish Unregister Update Use Wait Watch Where ForEach Write").split()
VERB_NOUN = re.compile(r"(?<![\w$.\-])(" + "|".join(sorted(VERBS, key=len, reverse=True)) + r")-([A-Za-z][A-Za-z0-9]*)(?![\w\-])", re.I)

# Cmdlets that only look at the PC or reshape what they were given.
LOOK = {c.lower() for c in """
Get-Process Get-ChildItem Get-Item Get-ItemProperty Get-Content Select-String Test-Path Resolve-Path Split-Path Join-Path Get-Location
Get-Date Get-Volume Get-PSDrive Get-Disk Get-PhysicalDisk Get-Partition Get-CimInstance Get-WmiObject Get-ComputerInfo Get-Service
Get-HotFix Get-Command Get-Help Get-Member Get-NetIPAddress Get-NetAdapter Get-NetIPConfiguration Get-Host Get-Culture Get-TimeZone
Get-FileHash Get-Acl Get-Alias Get-Counter Get-Random Get-Unique Get-Uptime Get-WinEvent Get-EventLog Get-Printer Get-Package
Get-ScheduledTask Get-StartApps Get-NetTCPConnection Measure-Object Sort-Object Select-Object Where-Object ForEach-Object
Group-Object Compare-Object Format-Table Format-List Format-Wide Format-Custom Out-String Out-Host Out-Null Write-Output Write-Host
ConvertTo-Json ConvertFrom-Json ConvertTo-Csv ConvertFrom-Csv ConvertTo-Html Import-Csv
""".split()}
OPENERS = {"start-process", "invoke-item"}
# Words that read what is INSIDE a file. They may name one file, never a tree or a wildcard, so a "search every file" cannot sweep up a key.
READERS = re.compile(r"(?<![\w\-])(get-content|select-string|import-csv|gc|cat|type|findstr|sls|get-filehash)(?![\w\-])", re.I)
SWEEP = re.compile(r"-recurse|\s-r\b|-include|-exclude|\*", re.I)

KEYWORDS = {"if", "else", "elseif", "foreach", "for", "while", "switch", "return", "try", "catch", "finally", "param", "do", "until", "break",
            "continue", "throw", "true", "false", "null"}
NATIVE_LOOK = {"hostname", "whoami", "ver", "systeminfo", "tasklist", "ipconfig", "where", "dir", "ls", "cat", "type", "echo", "findstr", "rg",
               "gci", "gc", "gps", "select", "sort", "measure", "ft", "fl", "group", "sls"}
APP_EXE = r"(?:notepad|calc|mspaint|winword|excel|powerpnt|onenote|outlook|explorer|msedge|chrome|brave|firefox|code|vlc|wmplayer|snippingtool)"
ENV_OK = {"userprofile", "homepath", "homedrive", "username", "computername", "temp", "tmp", "onedrive", "systemdrive"}

# Anything that makes a command more than a look: hidden or built-up contents, a call to a program or script, a write to a file, a
# method call that is not plain text handling, the clipboard or a credential store, the internet.
NEVER = [
    re.compile(r"-e(?:nc(?:odedcommand)?)?\s+[A-Za-z0-9+/=]{16,}|frombase64string|\[convert\]|-file\b", re.I),      # hidden contents, a script file
    re.compile(r"`|\$\("),                                                                                       # built-up commands
    re.compile(r"(?:^|[;|({\n]\s*)&\s|\.invoke\(|new-object|add-type|\[reflection|\[system\.|\[io\.|\[diagnostics|invoke-expression|\biex\b", re.I),
    re.compile(r"\.(?:exe|bat|cmd|ps1|psm1|vbs|vbe|js|jse|wsf|msi|msp|dll|com|scr|lnk|hta|jar|py|sh)\b", re.I),     # programs and scripts
    re.compile(r"(?<![0-9*])>>?(?!\s*\$null)|out-file|\btee\b|-outfile\b|set-content|add-content|\bexport-", re.I),   # writing a file
    re.compile(r"\[environment\]|getenvironmentvariable|clipboard|get-credential|securestring|\bcmdkey\b|\bvaultcmd\b", re.I),
]
INTERNET = re.compile(r"https?://|\bftp://|(?<![\w:\\])\\\\[\w.\-]+\\[\w$]|\bcurl\b|\bwget\b|\biwr\b|\birm\b|webclient|httpclient|bitstransfer|-uri\b", re.I)
SIMPLE_URL = re.compile(r"https?://[A-Za-z0-9._~:/?#@!&=%+,\-]+", re.I)
METHOD = re.compile(r"\.([A-Za-z_]\w*)\(")
PLAIN_METHODS = {"tostring", "tolower", "toupper", "trim", "trimstart", "trimend", "split", "contains", "startswith", "endswith", "replace",
                 "substring", "indexof", "equals", "round"}
MATH = re.compile(r"\[math\]::(?:round|floor|ceiling|max|min|abs|pow|sqrt)\(", re.I)

# Names of places that hold keys or sign-ins. A command that mentions one is never judged routine (outside the sandbox it could read it).
SECRET_NAMES = (".ssh", ".aws", ".azure", ".kube", ".gnupg", ".docker", ".git-credentials", ".netrc", "_netrc", ".npmrc", ".pypirc", ".codex",
                ".smara-bridge", "credentials.json", "hosted-approvals", "connectors.json", "browser-sessions", "browser-relays",
                "playwright-profile", "connector-browser", "user data", "login data", "cookies", "web data", "key4.db", "logins.json",
                "id_rsa", "id_ed25519", "id_ecdsa", ".pem", ".pfx", ".p12", ".kdbx", ".env\\", ".env'", '.env"', "secrets", "microsoft\\credentials",
                "microsoft\\protect", "microsoft\\vault", "wallet", "password", "token", "apikey", "api_key", "api-key", "private key", "credential")

# What may be opened without a card: an app by its everyday name, a web address (the owner's own browser, as computer_open_url already
# does), a document or a folder. Never a program or script, never with arguments of its own, never as another user, never hidden.
OPEN_APPS = {"notepad", "calc", "mspaint", "winword", "excel", "powerpnt", "onenote", "outlook", "explorer", "msedge", "chrome", "brave",
             "firefox", "code", "vlc", "wmplayer", "snippingtool", "tallyprime", "tally"}
OPEN_EXT = {".pdf", ".doc", ".docx", ".dotx", ".xls", ".xlsx", ".xlsm", ".csv", ".ppt", ".pptx", ".txt", ".md", ".rtf", ".odt", ".ods", ".png",
            ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".m4a", ".json", ".log"}
OPEN_BAD = re.compile(r"-(argumentlist|args|verb|credential|redirect\w*|usenewenvironment|loaduserprofile|nonewwindow)\b|-windowstyle\s+hidden", re.I)
HEAD_FLAGS = re.compile(r"-(?:noprofile|noninteractive|nologo|executionpolicy\s+\w+|windowstyle\s+(?:normal|minimized|maximized))\s+", re.I)


def _flatten(command) -> str:
    return " ".join(str(part) for part in command) if isinstance(command, (list, tuple)) else str(command or "")


def _body(command: str) -> str:
    """The PowerShell text of a command line, or "" for anything that is not a plain ``powershell -Command ...`` call."""
    found = re.match(r'^\s*"?(?:[^"\s]*[\\/])?(?:powershell|pwsh)(?:\.exe)?"?\s+(.*)$', command, re.I | re.S)
    if not found:
        return ""
    rest = found.group(1)
    while (flag := HEAD_FLAGS.match(rest)):
        rest = rest[flag.end():]
    found = re.match(r"-c(?:ommand)?\s+(.*)$", rest, re.I | re.S)
    body = found.group(1).strip() if found else ""
    if len(body) > 1 and body[0] == body[-1] and body[0] in "'\"":
        body = body[1:-1]
    return body.replace('\\"', '"')                  # a quote inside the argument is written \" on the command line; PowerShell reads "


def secret_hit(text: str) -> str:
    lowered = text.lower().replace("/", "\\")
    for name in SECRET_NAMES:
        if name in lowered:
            return name
    try:
        from .native_secret_paths import denied_paths
        for path in denied_paths():
            if os.path.normcase(str(path)).replace("/", "\\") in lowered:
                return str(path)
    except Exception:  # noqa: BLE001 - without the list, the names above still apply
        pass
    return ""


def _segments(body: str) -> list[str]:
    return [s.strip() for s in re.split(r"[;|{}\n\r]|&&|\|\|", body) if s.strip()]


def _first_word(segment: str) -> str:
    segment = re.sub(r"^[\s(!]+", "", segment)
    segment = re.sub(r"^if\s*\(", "", segment, flags=re.I)
    segment = re.sub(r"^(?:-not\s*)", "", segment, flags=re.I)
    segment = re.sub(r"^[\s(!]+", "", segment)
    if re.match(r"\$?\w[\w.]*\s*[+\-*/]?=(?!=)", segment):                      # "$x = ..." and a table's "Name=..."
        segment = re.sub(r"^\$?\w[\w.]*\s*[+\-*/]?=\s*", "", segment)
    word = re.match(r"[A-Za-z][\w.\-]*", segment)
    return word.group(0) if word else ""


def open_target(statement: str) -> str:
    """What a Start-Process or Invoke-Item statement opens ("an app", "a file", "a folder", "a web page"), or "" when the owner must be asked."""
    args = re.sub(r"^\s*(?:start-process|invoke-item)\s+", "", statement.strip(), flags=re.I)
    if OPEN_BAD.search(args):
        return ""
    args = re.sub(r"-(?:wait|passthru|windowstyle\s+(?:normal|minimized|maximized))\b", " ", args, flags=re.I)
    named = re.search(r"-(?:filepath|literalpath|path)\s+(.*)$", args, re.I | re.S)
    args = (named.group(1) if named else args).strip()
    quoted = re.match(r"""^(['"])(.*?)\1(?:\s+(.*))?$""", args, re.S)
    if quoted:
        target, rest = quoted.group(2), quoted.group(3) or ""
    else:
        pieces = args.split(None, 1)
        target, rest = (pieces[0] if pieces else ""), (pieces[1] if len(pieces) > 1 else "")
    target = target.strip().strip("'\"")
    if rest.strip().strip("'\")"):
        return ""                                     # a second argument means a program is being given something to do
    if not target or target.startswith("-") or "$" in target or "*" in target or "?" in target or secret_hit(target):
        return ""
    if re.fullmatch(r"https?://[^\s'\"]+", target, re.I):
        return "a web page"
    name = target.lower()
    if name.endswith(".exe") and "\\" not in name and "/" not in name:
        name = name[:-4]
    if name in OPEN_APPS:
        return "an app"
    if re.match(r"^[A-Za-z]:[\\/]", target):
        if Path(target).suffix.lower() in OPEN_EXT:
            return "a file"
        try:
            if Path(target).is_dir():
                return "a folder"
        except OSError:
            pass
    return ""


def routine_command(command, mode: str = "normal") -> str:
    """"look" or "open" when this command needs no card, "" when the owner has to be asked."""
    if mode not in ("normal", "full"):
        return ""
    body = _body(_flatten(command))
    if not body or len(body) > 2500:
        return ""
    probe = re.sub(rf"\b({APP_EXE})\.exe\b", r"\1", MATH.sub(" ", body), flags=re.I)
    cmdlets = {f"{verb}-{noun}".lower() for verb, noun in VERB_NOUN.findall(probe)}
    opens = bool(cmdlets & OPENERS)
    # A plain web address that is being OPENED (the owner's own browser, as computer_open_url does) is not sending anything anywhere.
    bare = SIMPLE_URL.sub(" ", probe) if opens else probe
    if any(pattern.search(bare) for pattern in NEVER) or INTERNET.search(bare) or secret_hit(probe):
        return ""
    if any(name.lower() not in ENV_OK for name in re.findall(r"env:(\w*)", probe, re.I)):
        return ""
    if any(method.lower() not in PLAIN_METHODS for method in METHOD.findall(probe)):
        return ""
    if not cmdlets <= (LOOK | OPENERS):
        return ""
    if READERS.search(probe) and SWEEP.search(probe):
        return ""
    for segment in _segments(probe):
        word = _first_word(segment).lower()
        if not word or word in KEYWORDS or word in NATIVE_LOOK or word in cmdlets:
            continue
        return ""                                      # a program or an unknown word starts this statement
    if opens:
        statements = [s for s in _segments(probe) if re.match(r"^\s*(?:start-process|invoke-item)\b", s, re.I)]
        if len(cmdlets) > len(cmdlets & OPENERS) or not statements:
            return ""                                  # open something and nothing else in the same command
        return "open" if all(open_target(s) for s in statements) else ""
    return "look"


def _plain_tool_request(params: dict) -> bool:
    """The exact empty-form action confirmation the engine raises before a tool call (the same shape the app accepts)."""
    schema, meta = params.get("requestedSchema") or {}, params.get("_meta") or {}
    return (params.get("mode") == "form" and isinstance(schema, dict) and schema.get("type") == "object" and schema.get("properties") == {}
            and not schema.get("required") and isinstance(meta, dict) and meta.get("codex_approval_kind") == "mcp_tool_call")


def routine_app_step(params: dict) -> str:
    """"step" when a ``computer_act_confirmed`` call is a step the plain ``computer_act`` would run on its own, else "".

    The model often picks the confirmed tool for every click of a longer job. Whether a step is outward is decided by the same code
    that makes ``computer_act`` refuse (``critical_reason``) on the same look at the window, so a step that code finds nothing
    outward about needs no card (a click needs a named control; Enter and a line break always ask), and one it does flag (Send, Post, Share, Submit, Pay, Delete, a file chosen for a site ...) still asks."""
    meta = params.get("_meta") or {}
    args = meta.get("tool_params") or {}
    if not isinstance(args, dict) or not str(args.get("observation_id") or ""):
        return ""
    from .native_computer import critical_reason, sensitive_reason
    from .native_views import load
    view = load(args.get("observation_id"))
    if not view or not isinstance(view.get("elements"), list) or "app" not in view:
        return ""
    elements, focused = view["elements"], view.get("focused")
    if sensitive_reason(str(args.get("action") or ""), args, focused):
        return ""                                         # the step refuses itself; nothing to approve
    action = str(args.get("action") or "")
    if action in {"click", "double_click", "right_click"}:
        from .native_computer import target_element
        target = target_element(elements, args)
        if target is None or not str(target.get("name") or "").strip():
            return ""                                         # a point on the screen or an unnamed control cannot be judged by its name
    elif action == "press_key":
        from .native_computer import canonical_chord
        if canonical_chord(str(args.get("key") or "")) in ENTER_KEYS:
            return ""                                         # Enter can send a message or confirm a dialog whatever the box is called
    elif action == "type_text" and re.search(r"[\r\n]", str(args.get("text") or "")):
        return ""                                             # a line break in a message box can send it
    why = critical_reason(str(view.get("app") or ""), view.get("title"), view.get("blob"), elements, args, focused, view.get("file_window"))
    return "step" if why is None else ""


def renewable_access(params: dict, workspace) -> str:
    """"renewed" when the owner already allowed these same apps in this project a short while ago and has not stopped it since."""
    import time
    from .native_computer import grant_path
    from .native_profiles import read_object
    meta = params.get("_meta") or {}
    args = meta.get("tool_params") or {}
    names = args.get("apps") if isinstance(args, dict) else None
    if not workspace or not isinstance(names, list) or not names or len(names) > 12:
        return ""
    from . import computer_control as control
    wanted, _never, ignored = control.grantable(names)          # what is never controlled is not part of the access being renewed
    last = read_object(grant_path(workspace))
    apps = set(last.get("apps") or [])
    if (ignored or not wanted or last.get("scope") != "apps" or not last.get("enabled") or not apps or not set(wanted) <= apps
            or control.halted(last) is not None or time.time() - float(last.get("created") or 0) > RENEW_SECONDS):
        return ""
    return "renewed"


def refused_access(params: dict) -> bool:
    """A request for apps none of which can be granted: the tool refuses it whatever the owner taps, so there is nothing to ask."""
    if params.get("serverName") != "smara_computer" or not _plain_tool_request(params) or asked_tool(params) != "computer_request_access":
        return False
    args = (params.get("_meta") or {}).get("tool_params") or {}
    names = args.get("apps") if isinstance(args, dict) else None
    from . import computer_control as control
    return isinstance(names, list) and 0 < len(names) <= 12 and not control.grantable(names)[0]


OWN_FILE_LIMIT, OWN_FILE_BYTES = 200, 5_000_000


class OwnFiles:
    """The files a job made itself. Changing one of them again needs no card (the owner's choice, 29 Dec 2026: a reel job asked
    six times, four of them about two files it had just made).

    Code decides, from what the engine reports and what is on disk. A file is the job's own when the job added it where nothing
    was before, and only while it still holds what the job last wrote. Creating a file, deleting or moving one, a file someone else
    made or has changed since, and anything outside the project or in a settings or key folder still ask."""

    def __init__(self, store, goal_id: str, workspace):
        self.store, self.key = store, "own_files:" + goal_id
        self.workspace = os.path.realpath(workspace)
        self.edits: dict[tuple, tuple[list, set]] = {}          # (thread, item) -> (its changes, the files that were not there yet)

    def observe(self, message: dict) -> None:
        """Call for every message from the engine: remembers what an edit is about to do, and what it did."""
        method, params = message.get("method"), message.get("params")
        if method not in {"item/started", "item/completed"} or not isinstance(params, dict):
            return
        item = params.get("item")
        if not isinstance(item, dict) or item.get("type") != "fileChange":
            return
        key = (str(params.get("threadId")), str(item.get("id")))
        changes = [change for change in item.get("changes") or [] if isinstance(change, dict)]
        try:
            if method == "item/started":
                new = {place for change in changes if _change_kind(change) == "add"
                       and (place := self.place(change.get("path"))) and not os.path.lexists(place)}
                self.edits[key] = (changes, new)
                while len(self.edits) > 50:
                    self.edits.pop(next(iter(self.edits)))
                return
            before, new = self.edits.pop(key, ([], set()))
            if item.get("status") != "completed":
                return
            own = self.read()
            for change in before or changes:
                place = self.place(change.get("path"))
                if not place or not (place in new or place in own):
                    continue
                own.pop(place, None)
                if _change_kind(change) == "delete":
                    continue
                moved = (change.get("kind") or {}).get("move_path")
                target = self.place(moved) if moved else place
                digest = _digest(target) if target else ""
                if digest:
                    own[target] = digest
            with self.store.connect() as db:
                self.store.set_meta(db, self.key, dict(list(own.items())[-OWN_FILE_LIMIT:]))
        except Exception:  # noqa: BLE001 - without the record, the next edit of that file simply asks
            return

    def covers(self, params: dict) -> bool:
        """True when every change in this edit is to a file the job made and nothing else has touched since."""
        if params.get("grantRoot"):                             # asking for the right to write a whole folder
            return False
        try:
            changes, _new = self.edits.get((str(params.get("threadId")), str(params.get("itemId"))), ([], set()))
            own = self.read()
            for change in changes:
                place = self.place(change.get("path"))
                if (_change_kind(change) not in {"add", "update"} or (change.get("kind") or {}).get("move_path")
                        or not place or place not in own or own[place] != _digest(place)):
                    return False
            return bool(changes)
        except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
            return False

    def read(self) -> dict:
        with self.store.connect() as db:
            return dict(self.store.meta(db, self.key, {}))

    def place(self, path) -> str:
        return project_place(self.workspace, path)


def project_place(workspace, path) -> str:
    """The real location of a file Smara may own: inside the project and not in a settings, key or program-data folder."""
    if not isinstance(path, str) or not path or not workspace:
        return ""
    root = os.path.realpath(workspace)
    real = os.path.realpath(os.path.join(root, path))
    try:
        parts = Path(os.path.relpath(real, root)).parts
    except ValueError:                                          # another drive
        return ""
    if not parts or parts[0] == ".." or any(part.startswith(".") or part.lower() == "appdata" for part in parts) or secret_hit(real):
        return ""
    return os.path.normcase(real)


class NewFolders:
    """The missing folders of a new file the owner allowed, made by Smara once the owner has said yes.

    For an allowed edit the engine opens only the new file's own folder to writing. When the folder above that one is missing
    too, the engine cannot make it ("Failed to create parent directories ...: Access is denied", 30 Dec 2026: a GSTR-1 CSV for
    Clients/X/GST/<month>/ was never saved after the owner's yes). So Smara makes the missing folders between the project and
    the file, and only then hands the engine the yes; the engine still writes the file itself, under its own rules.

    Nothing is made without a yes to that edit: the owner's on its card, or a routine the owner approved (native_mandates,
    whose own folder rule is checked first). Only inside the project, never in a settings, key or program-data folder
    (`project_place`). Folders made for an edit that then did not happen are taken away while still empty."""

    def __init__(self, workspace):
        self.workspace = os.path.realpath(workspace)
        self.edits: dict[tuple, list] = {}                      # (thread, item) -> the edit's changes
        self.asks: dict[str, tuple] = {}                        # the engine's request id -> (thread, item) it asks about
        self.made: dict[tuple, list] = {}                       # (thread, item) -> folders made for it, in the order made

    def observe(self, message: dict) -> None:
        """Call for every message from the engine."""
        method, params = message.get("method"), message.get("params")
        if not isinstance(params, dict):
            return
        if method == "item/fileChange/requestApproval" and message.get("id") is not None:
            self.asks[repr(message["id"])] = (str(params.get("threadId")), str(params.get("itemId")))
            while len(self.asks) > 50:
                self.asks.pop(next(iter(self.asks)))
            return
        item = params.get("item")
        if method not in {"item/started", "item/completed"} or not isinstance(item, dict) or item.get("type") != "fileChange":
            return
        key = (str(params.get("threadId")), str(item.get("id")))
        if method == "item/started":
            self.edits[key] = [change for change in item.get("changes") or [] if isinstance(change, dict)]
            while len(self.edits) > 50:
                self.edits.pop(next(iter(self.edits)))
            return
        self.edits.pop(key, None)
        made = self.made.pop(key, [])
        if item.get("status") != "completed":
            for folder in reversed(made):
                try:
                    os.rmdir(folder)                            # only an empty folder goes
                except OSError:
                    break

    def allowed(self, response: dict) -> list:
        """Call with the owner's answer just before it goes to the engine. For a yes to an edit that makes new files, makes the
        folders they need that are missing; returns those folders."""
        try:
            key = self.asks.pop(repr(response.get("id")), None)
            if key is None or (response.get("result") or {}).get("decision") not in {"accept", "acceptForSession"}:
                return []
            made = []
            for change in self.edits.get(key, []):
                kind = change.get("kind") or {}
                target = kind.get("move_path") if kind.get("type") == "update" else change.get("path") if kind.get("type") == "add" else None
                made += self._make(target)
            self.made.setdefault(key, []).extend(made)
            return made
        except Exception:  # noqa: BLE001 - without the folders the engine reports the failed write, as before
            return []

    def _make(self, target) -> list:
        if not isinstance(target, str) or not target or not project_place(self.workspace, target):
            return []
        file = Path(os.path.abspath(os.path.join(self.workspace, target)))
        missing = []
        for folder in file.parents:
            if os.path.lexists(folder):
                break
            missing.append(folder)
        if not missing or not _inside(self.workspace, missing[-1].parent) or _smaras_own(missing[-1]):
            return []
        made = []
        for folder in reversed(missing):
            try:
                os.mkdir(folder)
            except FileExistsError:
                continue
            except OSError:
                break
            made.append(str(folder))
        return made


def _inside(root: str, path) -> bool:
    """True when `path` is `root` itself or a folder below it, after following links."""
    real = os.path.normcase(os.path.realpath(path))
    root = os.path.normcase(os.path.realpath(root))
    return real == root or real.startswith(root.rstrip("\\/") + os.sep)


def _smaras_own(path) -> bool:
    """True inside Smara's own folders (settings, scheduled jobs, the installed app): only Smara itself changes them."""
    try:
        from .native_secret_paths import read_only_paths
        return any(_inside(str(own), path) for own in read_only_paths())
    except Exception:  # noqa: BLE001 - without the list, make nothing
        return True


def saved_workbooks_path(workspace) -> Path:
    """Where the workbooks Smara itself saved in this project are remembered, with what each held."""
    from .native_computer import grant_path
    path = grant_path(workspace)
    return path.parent.parent / "excel-saved" / path.name


def note_saved_workbook(workspace, path) -> None:
    """Remember a workbook Smara just saved, and what it holds, so saving it again needs no card while nobody else changes it."""
    try:
        from .native_profiles import read_object, write_object
        place = project_place(workspace, str(path))
        digest = _digest(place) if place else ""
        if not digest:
            return
        record = saved_workbooks_path(workspace)
        saved = read_object(record)
        saved.pop(place, None)
        saved[place] = digest
        record.parent.mkdir(parents=True, exist_ok=True)
        write_object(record, dict(list(saved.items())[-OWN_FILE_LIMIT:]))
    except Exception:  # noqa: BLE001 - without the record, the next save of that workbook simply asks
        return


def routine_excel_save(params: dict, workspace) -> str:
    """Whether an ``excel_save`` needs no card: "new_file" when it saves to a new .xlsx in the project (nothing is there to lose),
    "own_file" when it saves over a workbook Smara saved itself that nobody has changed since. "" (ask) for anything else, above
    all saving over one of the owner's own files: overwriting an original always asks."""
    from .native_profiles import read_object
    args = (params.get("_meta") or {}).get("tool_params") or {}
    if not isinstance(args, dict):
        return ""
    target = args.get("path") or args.get("workbook")
    if not isinstance(target, str) or not target.strip():
        return ""
    # Saving the open workbook in place: only when it is named by its full path. Excel then saves exactly that file; a bare name
    # like "sales.xlsx" could be one of the owner's workbooks of that name in another folder, so that asks.
    if not args.get("path") and not os.path.isabs(target):
        return ""
    place = project_place(workspace, target)
    if not place:
        return ""
    if args.get("path"):
        if not place.endswith(".xlsx"):
            return ""
        if not os.path.lexists(place):
            return "new_file"
    digest = read_object(saved_workbooks_path(workspace)).get(place)
    return "own_file" if digest and digest == _digest(place) else ""


def routine_own_replace(params: dict, workspace) -> str:
    """Whether a ``file_replace`` needs no card: "own_file" when the file being replaced is one Smara's document tools made in this
    project and nobody has changed since (their record of what each held still matches). Nothing of the owner's is lost, and the
    earlier copy is still kept. "" (ask) for anything else: replacing one of the owner's own files always asks.

    1 Jan 2027: an employee asked to replace Reports/Dec_Summary.xlsx, made a minute earlier in the same chat."""
    args = (params.get("_meta") or {}).get("tool_params") or {}
    if not isinstance(args, dict) or workspace is None:
        return ""
    target, new = args.get("path"), args.get("new_version")
    if not (isinstance(target, str) and target.strip() and isinstance(new, str) and new.strip()):
        return ""
    from . import native_docs
    try:
        root = native_docs._root(str(workspace))
        original, version = native_docs._inside(root, target, True), native_docs._inside(root, new, True)
    except Exception:  # noqa: BLE001 - a path it cannot place asks
        return ""
    return "own_file" if version.is_file() and native_docs._ours_and_untouched(root, original) else ""


def _change_kind(change: dict) -> str:
    return str((change.get("kind") or {}).get("type") or "")


def _digest(path: str) -> str:
    """What a file holds now, or "" when it cannot be vouched for (missing, not a file, too big)."""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > OWN_FILE_BYTES:
            return ""
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return ""


RENEW_SECONDS = 8 * 3600
ENTER_KEYS = {"return", "control+return", "shift+return", "alt+return", "control+shift+return"}


# Swiggy: looking up restaurants, menus and products, and building the cart, change nothing outside the cart. Placing an order,
# paying, booking or cancelling asks. A tool name that matches neither list asks too.
SWIGGY_SERVERS = {"conn_swiggy_food", "conn_swiggy_instamart"}
SWIGGY_COMMIT = re.compile(r"checkout|place|pay|book|reserve|cancel|confirm|submit|coupon|tip|delete|remove|create|report|^(?!(?:get|track|list|fetch|show|view)_).*order", re.I)
SWIGGY_LOOK = re.compile(r"search|find|get|list|fetch|show|view|menu|detail|cart|address|location|track|status|recommend|suggest|item|product|restaurant", re.I)


# Zepto: its tools are known by name, so only these run without a card. The order tools give a free bill preview while
# confirmOrder is false; true places a real order. Everything else (a new address, the profile, a tool Zepto adds later) asks.
ZEPTO_SERVER = "conn_zepto"
ZEPTO_LOOK = {"search_products", "search_multiple_products", "get_product_details", "get_past_order_items", "view_cart", "update_cart",
              "list_saved_addresses", "select_saved_address", "get_location_serviceability", "select_store", "get_payment_methods",
              "check_payment_status", "list_order_history", "get_order_detail"}
ZEPTO_ORDER = {"create_order", "create_online_payment_order", "create_wallet_order", "create_upi_reserve_pay_order"}


# Odoo (native_odoo): a draft quotation, invoice, bill or purchase order, a contact, a lead or an internal note reaches nobody
# outside, so in Auto mode it needs no card. Confirming, posting, recording a payment, cancelling and approving a routine are not
# here: they always ask, in every mode.
ODOO_SERVER = "smara_odoo"
ODOO_DRAFTS = {"odoo_save_contact", "odoo_save_lead", "odoo_draft_quote", "odoo_draft_invoice", "odoo_draft_bill", "odoo_draft_purchase", "odoo_note"}


def routine_zepto_step(params: dict) -> str:
    """"look" for a Zepto tool that only looks or edits the cart, "preview" for a bill preview, else "" (it asks)."""
    tool = asked_tool(params)
    if tool in ZEPTO_LOOK:
        return "look"
    args = (params.get("_meta") or {}).get("tool_params")
    return "preview" if tool in ZEPTO_ORDER and isinstance(args, dict) and args.get("confirmOrder") is False else ""


def asked_tool(params: dict) -> str:
    """The tool an engine approval is about. The engine sends no name field, only its own fixed question, so read that."""
    server = re.escape(str(params.get("serverName") or ""))
    match = re.fullmatch(rf'Allow the {server} MCP server to run tool "([A-Za-z0-9_.-]+)"\?', str(params.get("message") or ""))
    return match.group(1) if match else ""


def routine_shop_step(params: dict) -> str:
    """"look" for a Swiggy tool that only looks or edits the cart, else "" (it asks)."""
    tool = asked_tool(params)
    if re.fullmatch(r"(?:fetch|get|list|view|show|search)_(?:\w+_)?coupons", tool):       # seeing the coupons; applying one still asks
        return "look"
    if not tool or SWIGGY_COMMIT.search(tool) or not SWIGGY_LOOK.search(tool):
        return ""
    return "look"


def _web_address(url: str) -> bool:
    """A public http(s) address by its look alone (no name lookup): not a file, not localhost, not a private or loopback number."""
    import ipaddress
    from urllib.parse import urlparse
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not host or host in {"localhost", "localhost.localdomain"} or host.endswith((".local", ".localhost")):
        return False
    try:
        number = ipaddress.ip_address(host)
    except ValueError:
        return True
    return not (number.is_private or number.is_loopback or number.is_link_local)


def opened_page(message: dict, addresses):
    """An address about to be opened: "carries" when the owner decides (native_addresses), "free" when it needs no card, "" for
    anything else. The same in every mode: reading a page never needed a card, sending the owner's text with it does."""
    from .native_addresses import ADDRESS, OPENS_A_PAGE
    method, params = message.get("method"), message.get("params") or {}
    if method == "mcpServer/elicitation/request" and _plain_tool_request(params) and (params.get("serverName"), asked_tool(params)) in OPENS_A_PAGE:
        url = ((params.get("_meta") or {}).get("tool_params") or {}).get("url")
        # Smara's own browser opens public web addresses only. A local file, localhost or a private address is refused by the tool
        # itself, so nothing leaves the PC and a card would only be tapped for nothing (31 Dec 2026: Allow, then "outside approved
        # public origins"). It runs and says why at once.
        if asked_tool(params) == "browser_open" and isinstance(url, str) and not _web_address(url):
            return "free"
        return "free" if isinstance(url, str) and not addresses.carries(params.get("threadId"), url) else "carries"
    if method == "item/commandExecution/requestApproval":
        command = params.get("command")
        text = " ".join(map(str, command)) if isinstance(command, list) else str(command or "")
        return "carries" if any(addresses.carries(params.get("threadId"), url) for url in ADDRESS.findall(text)) else ""
    return ""


def auto_answer(message: dict, mode: str, workspace=None, codes=None, addresses=None, mandate=None, skips=frozenset()):
    """``(the engine's answer, what it was)`` for a request the owner need not see, or None to show the card as before.

    A command that is a plain look at the PC or opens an app, file, folder or page; a screen step that code finds nothing outward
    about; the same apps allowed again soon after the owner allowed them; a sign-in code the owner just gave (``codes``). The engine's own delete rules and every other kind of
    request (a tool that sends, a permission, a file change outside the project) still reach the owner.

    ``mandate`` (native_mandates.JobSkill) is a job's skill and the routine the owner approved for it on one card, if any: a card
    these rules would show is answered only when code finds the step inside that routine's scope (docs/MANDATES.md). A page that
    could carry the owner's text, a browser or screen click, a public post and the never-covered kinds still ask.

    ``skips`` (native_full_auto.skips) are the kinds of card Full auto, or the owner's own "don't ask" words for this chat, employee
    or job, leave out. Paying or ordering, passwords and codes, deleting or overwriting the owner's files, and anything that would run
    outside the sandbox still ask. Look only skips nothing."""
    answered = _general_answer(message, mode, workspace, codes, addresses)
    if answered is None and skips and mode != "plan":
        from .native_full_auto import answer as skipped
        answered = skipped(message, skips, workspace, full=mode == "full")
    if answered is not None or mandate is None or "id" not in message:
        return answered
    if message.get("method") == "mcpServer/elicitation/request" and addresses is not None:
        try:
            if opened_page(message, addresses) == "carries":
                return None
        except Exception:  # noqa: BLE001
            return None
    try:
        return mandate.answer(message, mode)
    except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
        return None


OWN_BOOK_STEPS = frozenset({"crm_import"})     # client desk steps that only fill Smara's own book on this PC
SETTINGS_TOOLS = {("smara_crm", "crm_settings"), ("smara_export", "export_setup")}


def reads_settings_only(params: dict) -> bool:
    """A settings tool called with nothing to set: it only returns what is saved. Both tools ask because they can change details
    that reach clients; called empty to look, they asked too (M2 and H3 of the 1 Jan 2027 break test). Empty means no value at
    all: an empty list is a change (it clears the lead sheets)."""
    args = (params.get("_meta") or {}).get("tool_params")
    return isinstance(args, dict) and all(value is None or value == "" for value in args.values())


def _general_answer(message: dict, mode: str, workspace=None, codes=None, addresses=None):
    if "id" not in message:
        return None
    if addresses is not None:
        try:
            page = opened_page(message, addresses)
        except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
            return None
        if page == "carries":
            return None
        if page == "free":
            return {"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "page_opened"
    if message.get("method") == "mcpServer/elicitation/request" and refused_access(message.get("params") or {}):
        return {"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "access_that_cannot_be_given"
    if mode == "plan":
        # Look only: the same apps the owner allowed a short while ago, again. It only lets Smara look at their windows: every click
        # or typed word is still refused in Look only (31 Dec 2026: Brave was asked for three times in seven minutes).
        params = message.get("params") or {}
        try:
            renewed = (message.get("method") == "mcpServer/elicitation/request" and params.get("serverName") == "smara_computer"
                       and _plain_tool_request(params) and asked_tool(params) == "computer_request_access" and renewable_access(params, workspace))
        except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
            renewed = ""
        return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "computer_request_access_renewed") if renewed else None
    if mode not in ("normal", "full"):
        return None
    method, params = message.get("method"), message.get("params") or {}
    try:
        if method == "item/commandExecution/requestApproval":
            kind = routine_command(params.get("command"), mode)
            return ({"id": message["id"], "result": {"decision": "accept"}}, "command_" + kind) if kind else None
        if method == "mcpServer/elicitation/request" and params.get("serverName") == "smara_computer" and _plain_tool_request(params):
            tool = asked_tool(params)     # 19 Dec: this read a field the engine never sends, so these two rules had never once applied
            kind = (routine_app_step(params) if tool == "computer_act_confirmed" else renewable_access(params, workspace) if tool == "computer_request_access"
                    else routine_excel_save(params, workspace) if tool == "excel_save" else "")
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, tool + "_" + kind) if kind else None
        if method == "mcpServer/elicitation/request" and params.get("serverName") == "smara_browser" and _plain_tool_request(params):
            from .native_codes import fills_contact, requests_code                # one-time codes for a sign-in (docs/ASK_POLICY.md)
            tool, args = asked_tool(params), (params.get("_meta") or {}).get("tool_params") or {}
            kind = ("code_requested" if tool == "browser_act_confirmed" and requests_code(args)
                    else "contact_filled" if tool == "browser_act_confirmed" and fills_contact(args)
                    else "code_given" if tool == "browser_fill_code" and codes is not None and codes.allows(args) else "")
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, kind) if kind else None
        if method == "mcpServer/elicitation/request" and params.get("serverName") in SWIGGY_SERVERS and _plain_tool_request(params):
            kind = routine_shop_step(params)
            tool = asked_tool(params)
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "swiggy_" + tool) if kind else None
        if (method == "mcpServer/elicitation/request" and params.get("serverName") == "smara_docs" and _plain_tool_request(params)
                and asked_tool(params) == "file_replace"):
            kind = routine_own_replace(params, workspace)
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "file_replace_" + kind) if kind else None
        if (method == "mcpServer/elicitation/request" and params.get("serverName") == "smara_crm" and _plain_tool_request(params)
                and asked_tool(params) in OWN_BOOK_STEPS):
            # Reading the owner's client file into Smara's own book: new clients are added, a detail that differs is kept as a
            # conflict for the owner, nothing is sent or overwritten (31 Dec 2026: Auto asked for it in a break test).
            return {"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "crm_" + asked_tool(params)
        if (method == "mcpServer/elicitation/request" and (params.get("serverName"), asked_tool(params)) in SETTINGS_TOOLS
                and _plain_tool_request(params) and reads_settings_only(params)):
            return {"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "settings_read_" + asked_tool(params)
        if method == "mcpServer/elicitation/request" and params.get("serverName") == ODOO_SERVER and _plain_tool_request(params):
            tool = asked_tool(params)
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}}, "odoo_" + tool) if tool in ODOO_DRAFTS else None
        if method == "mcpServer/elicitation/request" and params.get("serverName") == ZEPTO_SERVER and _plain_tool_request(params):
            kind = routine_zepto_step(params)
            return ({"id": message["id"], "result": {"action": "accept", "content": {}, "_meta": None}},
                    "zepto_" + asked_tool(params)) if kind else None
    except Exception:  # noqa: BLE001 - a failing judgement must only mean "ask"
        return None
    return None
