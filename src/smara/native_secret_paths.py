"""Key and credential folders that commands run by the agent may never read.

The engine runs every shell command inside its Windows sandbox. By default that sandbox lets a command read any file on
the PC. These places hold keys, saved sign-ins and Smara's own secrets, so the sandbox denies them (read and write).
Only paths that exist when the engine starts are listed: a missing one stops the engine's own file helper from starting
(tried with the real runtime). A folder made later is covered the next time the engine starts.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PROFILE = "smara"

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
SMARA_STATE_ENTRIES = ("credentials.json", "hosted-approvals.json", "connectors.json", "browser-sessions", "browser-relays")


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
    unique: dict[str, Path] = {}
    for path in paths:
        resolved = Path(os.path.abspath(path))
        if not resolved.exists():
            continue
        unique.setdefault(os.path.normcase(str(resolved)), resolved)
    return list(unique.values())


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
    """Engine flags that pick the sandbox profile: the built-in `parent` (":workspace" or ":read-only") minus the secrets.

    A permission profile replaces `sandbox_mode`, so callers pass these instead of it, never both.
    """
    if parent not in {":workspace", ":read-only"}:
        raise ValueError("parent must be :workspace or :read-only")
    # A JSON string is a valid TOML basic string (ensure_ascii=False keeps non-Latin user names out of surrogate escapes).
    rules = ", ".join(json.dumps(str(path), ensure_ascii=False) + ' = "deny"' for path in denied_paths(runtime_home))
    return ["-c", f'default_permissions="{PROFILE}"',
            "-c", f'permissions.{PROFILE}={{extends = "{parent}", filesystem = {{{rules}}}}}']
