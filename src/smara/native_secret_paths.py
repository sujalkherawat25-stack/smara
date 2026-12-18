"""Key and credential folders that commands run by the agent may never read.

The engine runs every shell command inside its Windows sandbox. By default that sandbox lets a command read any file on
the PC. These places hold keys, saved sign-ins and Smara's own secrets, so the sandbox denies them (read and write).
Only paths that exist when the engine starts are listed: a missing one stops the engine's own file helper from starting
(tried with the real runtime). A folder made later is covered the next time the engine starts.
"""
from __future__ import annotations

import json
import os
import re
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


# ---- Smara's own file tools -----------------------------------------------------------------------------------------
# doc_read, doc_make, upload_file, read_document, inspect_workspace_pdf and the Excel tools run in the engine's helper,
# outside the sandbox, so the sandbox's deny list does not cover them. They stay inside the project folder, but the
# owner may pick a folder that holds secrets (their whole home folder, a drive, a folder with a copied key), so they
# check this too, at call time (a folder made after the engine started is covered).
_SECRET_NAME = re.compile(
    r"(?i)^(?:\.env(?:\..+)?|\.netrc|_netrc|\.npmrc|\.pypirc|\.git-credentials|credentials\.json"
    r"|id_(?:rsa|dsa|ecdsa|ed25519)(?:\.\w+)?|.+-logins\.dat|hosted-approvals\.json|connectors\.json)$"
    r"|(?i:\.(?:pem|key|pfx|p12|kdbx|ppk|jks|keystore)$)")


def _norm(path: Path) -> str:
    try:
        return os.path.normcase(str(path.resolve()))
    except OSError:
        return os.path.normcase(os.path.abspath(path))


def _under(path: str, base: str) -> bool:
    return path == base or path.startswith(base.rstrip("\\/") + os.sep)


def secret_reason(path: Path) -> str:
    """Why a file tool that runs outside the sandbox must not touch `path` ("" when it may)."""
    from .native_profiles import state_path
    here = _norm(path)
    protected = [_norm(p) for p in denied_paths()] + [_norm(state_path().parent)]
    if any(_under(here, base) for base in protected):
        return "That file belongs to Smara or holds keys or saved sign-ins, so the agent cannot open it."
    if _SECRET_NAME.search(path.name):
        return "That looks like a key or a password file, so the agent cannot open it."
    return ""


def refuse_secret(path: Path, error=ValueError) -> None:
    reason = secret_reason(path)
    if reason:
        raise error(reason)


def refuse_stream_name(name, error=ValueError) -> None:
    """A ':' after the drive is an NTFS alternate data stream (hidden bytes attached to a file), never a real file name.

    Check the name as the model wrote it: once resolved, Windows drops a default-stream suffix like ``::$DATA``.
    """
    text = str(name)
    drive = Path(text).drive
    if ":" in text[len(drive):]:
        raise error("File names cannot contain ':'.")
