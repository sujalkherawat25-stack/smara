"""User-only owned-browser settings and handoff control; no model authority."""
import os
from pathlib import Path
import re
import time
import uuid
from .native_profiles import read_object, write_object, state_path
from .native_goals import workspace_key

# The window is shown by default: the owner should be able to watch what Smara does (they can hide it in Settings).
DEFAULTS = {"visible": True, "transfers": False, "max_actions": 80, "seconds": 900}


MODES = ("ask", "normal", "plan", "full")
# Auto and Full auto: routine steps run on their own. Full auto also lets outward steps go ahead, except money, passwords and codes,
# and deleting or overwriting the owner's files (native_full_auto).
AUTO = ("normal", "full")


def mode_path():
    return state_path().parent / "permission-mode.json"


def current_mode():
    """The mode the owner chose in the app (Ask every step, Auto, Full auto or Look only), read fresh by the browser helper on every step.

    The app writes it whenever the owner changes it. A missing, unreadable or unknown value counts as "ask": the helper
    then sends every step through the confirmed tool, which always asks, so a lost file can only make it more careful."""
    try:
        value = read_object(mode_path()).get("mode")
    except (OSError, RuntimeError, ValueError):
        return "ask"
    return value if value in MODES else "ask"


def set_mode(value):
    if value not in MODES:
        raise ValueError("Choose Ask every step, Auto, Full auto or Look only")
    write_object(mode_path(), {"mode": value, "updated": time.time()})
    return value


LOOK_ONLY_WAIT_S = 25     # inside the 45 seconds a browser step and the 60 a screen step may take


class LookOnlyWait:
    """Look only stopped a click or a typed word. While Look only is on and Smara is working, the app shows a Switch to Auto
    button above the message box; the first step it stops in this chat or job (one tool server) waits a little for that tap,
    so one tap lets that same step go ahead. Every later one is refused at once while Look only stays on: no loop of tries,
    no long waits.

    31 Dec 2026: the PC was left in Look only, an employee's LinkedIn job was refused click after click and kept trying, and
    the mode menu could not be changed while it worked."""

    def __init__(self, mode, seconds=None):
        self.mode, self.seconds = mode, seconds          # None: LOOK_ONLY_WAIT_S as it is when a step waits
        self.waited = False

    def allows(self) -> bool:
        """True when the owner is (now) not in Look only, so the step may go ahead."""
        if self.mode() != "plan":
            self.waited = False      # Look only switched on again later is a new stretch, with its own one wait
            return True
        if self.waited:
            return False
        self.waited = True
        for _ in range(int((LOOK_ONLY_WAIT_S if self.seconds is None else self.seconds) * 2)):
            time.sleep(.5)
            if self.mode() != "plan":
                return True
        return False


def options(workspace):
    from .native_management import settings_path
    return {**DEFAULTS, **read_object(settings_path()).get("browser", {}).get(workspace_key(workspace), {})}


class Control:
    def __init__(self, workspace):
        self.id = uuid.uuid4().hex
        self.path = state_path().parent / "browser-sessions" / (self.id + ".json")
        import psutil
        forget_ended(self.path.parent)
        write_object(self.path, {"id": self.id, "workspace": workspace_key(workspace), "pid": os.getpid(), "process_created": psutil.Process().create_time(),
            "paused": False, "stopped": False, "closed": False, "updated": time.time()})

    def update(self, **values):
        from .native_management import management_lock
        with management_lock():
            current = read_object(self.path)
            write_object(self.path, {**current, **values, "updated": time.time()})

    def state(self): return read_object(self.path)


def stop_owned(value):
    """Terminate only the identified MCP server and its current owned helpers."""
    import psutil
    try:
        owner = psutil.Process(value["pid"])
        if owner.create_time() != value["process_created"]: return
        command = owner.cmdline()
        if "smara.native_browser" not in command and "--native-browser" not in command: return
        children = [(child, child.create_time()) for child in owner.children(recursive=True)]
        for child, created in reversed(children):
            if child.is_running() and child.create_time() == created: child.terminate()
        owner.terminate()
    except (KeyError, psutil.NoSuchProcess):
        return  # Already closed; never infer a replacement process's ownership.
    except psutil.AccessDenied:
        raise ValueError("Could not stop the owned browser helper; close its window or disconnect Smara") from None


def alive(value):
    import psutil
    try: return psutil.Process(value["pid"]).create_time() == value["process_created"]
    except (KeyError, psutil.Error): return False


def forget_ended(directory):
    """Remove the records of browsers whose helper has exited. A helper that is ended with its chat never marks its record closed."""
    import psutil
    for path in directory.glob("*.json"):
        try:
            value = read_object(path)
            try:
                if psutil.Process(value["pid"]).create_time() == value["process_created"]: continue
            except psutil.NoSuchProcess: pass
            path.unlink(missing_ok=True)
        except (KeyError, OSError, RuntimeError, ValueError, psutil.Error): continue      # cannot tell: leave it


def clear_browser_data():
    """Sign Smara's own browser out of everything: delete its profile (cookies, history, saved pages) and the sign-ins
    copied for other chats' windows. Saved site logins in the vault are separate and keep their own Remove buttons.
    Refused while a Smara browser window is open, because Chromium holds the profile until it closes."""
    import shutil
    from .native_runtime import runtime_home
    directory = state_path().parent / "browser-sessions"
    if directory.exists() and any(not value.get("closed") and alive(value) for value in map(read_object, directory.glob("*.json"))):
        raise ValueError("Close Smara's browser first (Stop it here, or finish the chat that uses it), then clear its data")
    profile = runtime_home() / "playwright-profile"
    try:
        if profile.exists():
            shutil.rmtree(profile)
    except OSError:
        raise ValueError("Smara's browser is still open somewhere (perhaps Teach). Close it, then try again") from None
    for leftover in (profile.parent / (profile.name + "-logins.dat"), profile.parent / (profile.name + "-logins.dat.tmp")):
        leftover.unlink(missing_ok=True)


def manage(request):
    if str(request.get("action") or "").startswith("dont_ask"):
        # The owner's own typed or spoken words (the app sends them; the model cannot), or the × that takes them back.
        from . import native_full_auto as words
        action, thread, agent = request["action"], str(request.get("thread_id") or ""), str(request.get("agent_id") or "")
        if action == "dont_ask_said": return words.owner_said(str(request.get("text") or ""), thread)
        if action == "dont_ask_forget": return words.forget(thread, agent)
        if action == "dont_ask_view": return words.view(thread, agent)
        raise ValueError("Invalid request")
    if request.get("action") == "mode":
        # Not about one project: the mode applies to every chat in this window. The app asks for it with no "mode" to read it.
        if set(request) - {"operation", "action", "mode"}: raise ValueError("Invalid mode request")
        return {"mode": set_mode(request["mode"]) if "mode" in request else current_mode()}
    from .native_management import preferences, management_lock, settings_path
    workspace = request.get("workspace", "")
    if not any(workspace_key(p["workspace"]) == workspace_key(workspace) for p in preferences()["projects"]):
        raise ValueError("Choose a registered project")
    action = request.get("action", "status")
    if action == "save":
        value = request.get("options", {})
        if not isinstance(value, dict) or set(value) != set(DEFAULTS): raise ValueError("Invalid browser settings")
        if (type(value["visible"]) is not bool or type(value["transfers"]) is not bool
                or type(value["max_actions"]) is not int or not 1 <= value["max_actions"] <= 500
                or type(value["seconds"]) is not int or not 60 <= value["seconds"] <= 3600):
            raise ValueError("Choose explicit browser visibility/transfers and bounded action/time limits")
        with management_lock():
            data = read_object(settings_path()); data.setdefault("browser", {})[workspace_key(workspace)] = value
            write_object(settings_path(), data)
    elif action in {"resume", "stop"}:
        identity = request.get("id", "")
        if not isinstance(identity, str) or not re.fullmatch("[a-f0-9]{32}", identity): raise ValueError("Invalid browser session")
        path = state_path().parent / "browser-sessions" / (identity + ".json")
        with management_lock():
            value = read_object(path)
            if value.get("workspace") != workspace_key(workspace) or value.get("closed"): raise ValueError("Browser session unavailable")
            if action == "resume" and not alive(value): raise ValueError("Browser helper exited; reconnect without replaying earlier actions")
            if action == "resume" and not value.get("paused"): raise ValueError("Browser is not handed off")
            write_object(path, {**value, "paused": False if action == "resume" else value["paused"],
                "stopped": action == "stop", "updated": time.time()})
        if action == "stop":
            stop_owned(value)
            with management_lock(): write_object(path, {**read_object(path), "closed": True})
    elif action == "clear_data":
        clear_browser_data()
    elif action != "status": raise ValueError("Unsupported browser control")
    sessions = []
    directory = state_path().parent / "browser-sessions"
    if directory.exists():
        for path in directory.glob("*.json"):
            value = read_object(path)
            # Only running browsers, and newest last. 2 Jan 2027: a PC had 168 records of browsers long gone, and the last 20 by
            # (random) file name left out the one that was open, so the Browser pane said no page was open.
            if value.get("workspace") == workspace_key(workspace) and not value.get("closed") and alive(value):
                value["alive"] = True
                value["live"] = bool(value.get("live"))      # that it can be shown; the port and its token stay in the file
                sessions.append(value)
    return {"options": options(workspace), "sessions": sorted(sessions, key=lambda value: value["process_created"])[-20:]}
