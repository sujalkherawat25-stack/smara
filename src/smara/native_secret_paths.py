"""Key and credential folders that commands run by the agent may never read.

The engine runs every shell command inside its Windows sandbox. By default that sandbox lets a command read any file on
the PC. These places hold keys, saved sign-ins and Smara's own secrets, so the sandbox denies them (read and write).
Only paths that exist when the engine starts are listed: a missing one stops the engine's own file helper from starting
(tried with the real runtime). A folder made later is covered the next time the engine starts.

Smara's own folders (settings, scheduled jobs, the installed app) are read-only for commands. Inside an ordinary project
they were never writable; a chat opened on the whole user folder made everything under it writable, these included, so a
command could change the approval mode or the employees without a card. Smara's own tool servers run outside the sandbox
and still save there. In a copy from the Microsoft Store, Windows keeps these folders inside the app's own package folder, so
the list names that real location too.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PROFILE = "smara"
LOOK_PROFILE = "smara_look"            # the "Look only" mode: the same rules, and nothing is writable

# Under the user's home folder.
HOME_ENTRIES = (
    ".ssh", ".aws", ".azure", ".config/gcloud", ".kube", ".gnupg", ".docker", ".git-credentials", ".netrc", "_netrc",
    ".npmrc", ".pypirc", ".codex", ".claude/.credentials.json", ".smara-bridge",
)
# Under %APPDATA% (roaming).
ROAMING_ENTRIES = ("gh", "Microsoft/Credentials", "Microsoft/Protect", "Microsoft/Crypto", "Microsoft/SystemCertificates",
                   "Mozilla/Firefox/Profiles", "Opera Software")
# Under %LOCALAPPDATA%: Windows' saved credentials and the browsers' saved logins and cookies.
LOCAL_ENTRIES = ("Microsoft/Credentials", "Microsoft/Vault", "Google/Chrome/User Data", "BraveSoftware/Brave-Browser/User Data",
                 "Microsoft/Edge/User Data", "Vivaldi/User Data", "Smara/connector-browser")
# Smara's own secrets, next to its settings file.
SMARA_STATE_ENTRIES = ("credentials.json", "hosted-approvals.json", "connectors.json", "browser-sessions", "browser-relays", "business")

# Smara's own folders under %LOCALAPPDATA%: scheduled jobs and logs, the installed app, the app window's data.
SMARA_LOCAL_ENTRIES = ("Smara", "Smara Desktop", "com.syntarus.smara.desktop")


def _package_copies(paths: list[Path]) -> list[Path]:
    """Where Windows keeps these for an app from the Store: Packages\\<app>\\LocalCache\\Roaming (or Local) holds that app's own
    copy of whatever it saves under %APPDATA% (or %LOCALAPPDATA%)."""
    home = Path.home()
    local = Path(os.path.abspath(os.getenv("LOCALAPPDATA", str(home / "AppData" / "Local"))))
    roots = {"Roaming": Path(os.path.abspath(os.getenv("APPDATA", str(home / "AppData" / "Roaming")))), "Local": local}
    try:
        caches = [package / "LocalCache" for package in (local / "Packages").iterdir()]
    except OSError:
        return []
    copies = []
    for name, root in roots.items():
        inside = [path.relative_to(root) for path in map(Path, map(os.path.abspath, paths)) if path.is_relative_to(root)]
        copies += [cache / name / entry for cache in caches if (cache / name).is_dir() for entry in inside]
    return copies


def _redirected(path: Path) -> bool:
    """True when this name works only inside a Store app: Windows answers it from the app's own folder."""
    real = os.path.normcase(os.path.realpath(path))
    return "\\localcache\\" in real and real != os.path.normcase(str(path))


def _existing(paths: list[Path]) -> list[Path]:
    unique: dict[str, Path] = {}
    for path in [*paths, *_package_copies(paths)]:
        named = Path(os.path.abspath(path))
        if named.exists():
            for found in (named, Path(os.path.realpath(named))) if _redirected(named) else (named,):
                unique.setdefault(os.path.normcase(str(found)), found)
    return list(unique.values())


def read_only_paths() -> list[Path]:
    """Smara's own folders: a command may look, but only Smara itself may change them."""
    from .native_profiles import state_path
    local = Path(os.getenv("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    denied = {os.path.normcase(str(path)) for path in denied_paths()}
    return [path for path in _existing([state_path().parent] + [local / entry for entry in SMARA_LOCAL_ENTRIES])
            if os.path.normcase(str(path)) not in denied]


def denied_paths(runtime_home: Path | None = None) -> list[Path]:
    from .native_management import vault_path
    from .native_profiles import state_path
    home = Path.home()
    roaming = Path(os.getenv("APPDATA", str(home / "AppData" / "Roaming")))
    local = Path(os.getenv("LOCALAPPDATA", str(home / "AppData" / "Local")))
    state = state_path().parent
    paths = [home / entry for entry in HOME_ENTRIES] + [roaming / entry for entry in ROAMING_ENTRIES]
    paths += [local / entry for entry in LOCAL_ENTRIES] + [state / entry for entry in SMARA_STATE_ENTRIES] + [vault_path()]
    if runtime_home is not None:
        paths.append(runtime_home / "playwright-profile")       # Smara's own browser: its cookies and sign-ins
    return _existing(paths)


def untrusted_project_flags(workspace: Path) -> list[str]:
    """Engine flags that keep a folder's own settings files from running anything.

    The engine marks every folder it is started in as "trusted" (it did this at the first chat, then remembers it), and
    a trusted folder's ``.codex/config.toml`` is read as settings. Those settings can name a program to start as a tool
    server: it runs as the owner, outside the sandbox, with no approval card, as soon as the chat opens. A folder that
    arrives from outside (a zip from a supplier, a shared drive, a cloned repository) could carry such a file. Saying
    "untrusted" for the project folder up front stops the engine from loading the folder's settings (and from trusting
    it afterwards). Smara's own tool servers come from the launch flags, not from the folder, so they are unaffected.
    """
    key = json.dumps(str(Path(os.path.abspath(workspace))), ensure_ascii=False)
    return ["-c", f'projects={{ {key} = {{ trust_level = "untrusted" }} }}']


def profile_flags(parent: str = ":workspace", runtime_home: Path | None = None) -> list[str]:
    """Engine flags that pick the sandbox profile: the built-in `parent` (":workspace" or ":read-only") minus the secrets, with
    Smara's own folders read-only.

    A permission profile replaces `sandbox_mode`, so callers pass these instead of it, never both.
    """
    if parent not in {":workspace", ":read-only"}:
        raise ValueError("parent must be :workspace or :read-only")
    # A JSON string is a valid TOML basic string (ensure_ascii=False keeps non-Latin user names out of surrogate escapes).
    entries = [(path, "read") for path in read_only_paths()] + [(path, "deny") for path in denied_paths(runtime_home)]
    # The sandbox's permission helper starts outside the Store package, where a redirected name does not exist: it would
    # protect nothing. The real location is in the list too, and it is the same folder.
    entries = [(path, access) for path, access in entries if not _redirected(path)]
    rules = ", ".join(f'{json.dumps(str(path), ensure_ascii=False)} = "{access}"' for path, access in entries)
    flags = ["-c", f'default_permissions="{PROFILE}"',
             "-c", f'permissions.{PROFILE}={{extends = "{parent}", filesystem = {{{rules}}}}}']
    if parent == ":workspace":
        flags += ["-c", f'permissions.{LOOK_PROFILE}={{extends = ":read-only", filesystem = {{{rules}}}}}']
    return flags


def keep_profile(message: dict) -> bool:
    """Make a message from the app keep the launch profile; True when the message was changed.

    The app names a mode with every message as a ``sandboxPolicy``. The engine then rebuilds the sandbox from that policy
    and carries over only the "deny" entries, so Smara's own folders became writable again. Naming the profile instead
    keeps every rule. Profile names are behind the engine's experimental switch, which is set when the app connects.
    """
    params = message.get("params")
    if not isinstance(params, dict):
        return False
    if message.get("method") == "initialize":
        params["capabilities"] = {**(params.get("capabilities") or {}), "experimentalApi": True}
        return True
    profile = {"workspaceWrite": PROFILE, "readOnly": LOOK_PROFILE}.get((params.get("sandboxPolicy") or {}).get("type"))
    if message.get("method") != "turn/start" or profile is None:
        return False
    del params["sandboxPolicy"]
    params["permissions"] = profile
    return True
