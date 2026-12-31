"""Launch Smara's source-built runtime; never fall back to an installed Codex.

This module owns process/transport setup only. The copied Rust core owns the
reason-act loop, sessions, approvals, sandbox, workers and recovery.
"""
from __future__ import annotations

import contextlib
import json
from importlib.resources import files
from importlib.metadata import version as distribution_version
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import uuid
from typing import Any


# Every message re-sends the whole conversation (no prompt cache on most providers), so long chats are compacted early:
# a chat that had grown to ~65k tokens made even "hi" take 8-10 s. The compacted summary keeps what matters.
# Smara is for models with a 1M-token context window or more, so long chats compact at 800k tokens. Earlier
# limits (32k, then 96k) compacted every few steps once pages and screenshots were in play, and the agent lost track of
# what it had done.
COMPACT_CONTEXT_TOKENS = 800_000
CHAT_UNLOAD_DELAY_SECONDS = 600


class NativeProjectActivity:
    """Conservative ownership projection; native events remain authoritative."""
    def __init__(self):
        self.pending, self.turns, self.completed, self.workers = set(), set(), set(), set()

    @property
    def busy(self):
        return bool(self.pending or self.turns or self.workers)

    def request(self, message):
        self.pending.add(json.dumps(message["id"]))

    def collaboration(self, item):
        if item.get("type") != "collabAgentToolCall":
            return
        for thread in item.get("receiverThreadIds") or []:
            status = (item.get("agentsStates") or {}).get(thread, {}).get("status")
            if status in {"completed", "failed", "shutdown", "notFound"}:
                self.workers.discard(thread)
            else:
                self.workers.add(thread)

    def observe(self, message):
        if "id" in message and not message.get("method"):
            self.pending.discard(json.dumps(message["id"]))
            result = message.get("result") or {}
            turn = result.get("turn") or {}
            if turn.get("status") == "inProgress" and turn.get("id") not in self.completed:
                self.turns.add(turn["id"])
            for resumed in (result.get("thread") or {}).get("turns", []):
                if resumed.get("status") == "inProgress" and resumed.get("id") not in self.completed:
                    self.turns.add(resumed["id"])
                for item in resumed.get("items") or []:
                    self.collaboration(item)
        params = message.get("params") or {}
        if message.get("method") in {"item/started", "item/completed"}:
            self.collaboration(params.get("item") or {})
        turn = params.get("turn") or {}
        if message.get("method") == "turn/started" and turn.get("id") not in self.completed:
            self.turns.add(turn["id"])
        if message.get("method") == "turn/completed":
            self.completed.add(turn["id"])
            self.turns.discard(turn["id"])
            self.workers.discard(params.get("threadId"))


def source_root() -> Path:
    return Path(__file__).resolve().parents[2]


def product_version() -> str:
    """Report the product release separately from the imported core's version."""
    root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else source_root()
    release = root / "release/VERSION"
    # Wheels carry the product version in their distribution metadata; frozen
    # builds must use their embedded file, never the developer's installed wheel.
    value = (release.read_text(encoding="utf-8").strip() if getattr(sys, "frozen", False) or release.is_file()
             else distribution_version("smara"))
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?", value):
        raise RuntimeError("Smara release version is invalid")
    return value


def source_manifest() -> dict:
    for candidate in (Path(sys.executable).parent / "native/UPSTREAM.json", source_root() / "native/UPSTREAM.json"):
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    return json.loads(files("smara").joinpath("native_assets/UPSTREAM.json").read_text(encoding="utf-8"))


def native_binary(explicit: str | None = None) -> Path:
    selected = explicit or os.getenv("SMARA_NATIVE_BINARY")
    candidates = ([Path(selected)] if selected else [
        Path(sys.executable).parent / "native" / "smara-native.exe",
        source_root() / "native" / "dist" / ("smara-native.exe" if os.name == "nt" else "smara-native"),
    ])
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise RuntimeError("Smara's copied native runtime has not been built. Run scripts/build-smara-native.ps1; no legacy or installed-Codex fallback is used.")


def _search_credential_available() -> bool:
    """Read protected search-key readiness only; never probe the network."""
    try:
        from .native_search import search_status
        return bool(search_status(protected_only=True).get("configured"))
    except Exception:
        return False


# A task sent from the owner's phone is answered through Smara's server, so the server (or whoever controls the owner's
# chat account) could answer "Allow" to anything. The engine itself therefore refuses the requests that would lift the
# sandbox: running a command outside it (also the only way to get the internet for a command), and asking for wider file
# or network access. Delete rules, file changes and tool cards (browser, apps, uploads) still ask, and can still be
# answered from the phone. The owner can do the refused things in a Desktop chat.
PHONE_APPROVAL_FLAGS = ["-c", 'approval_policy={ granular = { sandbox_approval = false, rules = true, skill_approval = false, '
                              'request_permissions = false, mcp_elicitations = true } }']


def launch_options(adapter: ResponsesAdapter, *, home: Path, workspace: Path, tools_enabled: bool = False, search_enabled: bool = False, workers_enabled: bool = False, browser_origins: list[str] | None = None, interactive: bool = False, computer: bool = False, agent_label: str = "", task_id: str = "", read_only: bool = False, phone_task: bool = False) -> tuple[list[str], dict[str, str]]:
    if not workspace.is_dir():
        raise ValueError("Workspace must be an existing directory")
    adapter.configure_memory(workspace)
    home.mkdir(parents=True, exist_ok=True)
    # Every delete command waits for the owner's OK (an approval card), even inside the project folder.
    from .native_delete_rules import write as write_delete_rules
    write_delete_rules(home)
    tool_args = (["--native-tools"] if getattr(sys, "frozen", False) else ["-m", "smara.native_tools"])
    tool_args += ["--workspace", str(workspace.resolve())]
    # A saved search credential is an explicit provider opt-in. Make public
    # research available without silently exposing local memory.
    search_only = search_enabled and not tools_enabled
    reader_args = list(tool_args)
    if not tools_enabled:
        reader_args.append("--standard-tools" if search_only else "--context-only")
    settings = {
        "model_provider": "smara_chat_adapter",
        "model": adapter.endpoint.model,
        "model_providers.smara_chat_adapter.name": "Smara configured model",
        "model_providers.smara_chat_adapter.base_url": adapter.base_url,
        "model_providers.smara_chat_adapter.env_key": "SMARA_NATIVE_WIRE_TOKEN",
        "model_providers.smara_chat_adapter.wire_api": "responses",
        "model_providers.smara_chat_adapter.requires_openai_auth": False,
        "model_providers.smara_chat_adapter.supports_websockets": False,
        "approval_policy": "on-request",
        # The sandbox ("workspace-write", or read-only) is set as a permission profile below, which also keeps
        # commands out of key and credential folders (native_secret_paths).
        "web_search": "disabled",
        "analytics.enabled": False,
        "check_for_update_on_startup": False,
        "shell_environment_policy.inherit": "core",
        # Smara has no OpenAI-account/plugin-marketplace integration. Avoid
        # background catalog clones and inherited app/plugin authorization.
        "features.plugins": False,
        "features.apps": False,
        "features.memories": False,
        "features.external_agent_memory_import": False,
        # The tool that asks the owner a question (an OTP, a choice). The engine keeps it off in ordinary chats and tasks, so
        # Smara was told to ask for a code with a tool that always refused (19 Dec 2026).
        "features.default_mode_request_user_input": True,
        "suppress_unstable_features_warning": True,
        "skills.include_instructions": True,
        # Standard context tools are always available; additional research and
        # memory capabilities are selected by the explicit scope argument.
        "mcp_servers.smara_readers.enabled": True,
        "mcp_servers.smara_readers.command": sys.executable,
        "mcp_servers.smara_readers.args": reader_args,
        "mcp_servers.smara_browser.enabled": False,
        "mcp_servers.smara_computer.enabled": False,
        "mcp_servers.smara_computer.command": sys.executable,
        "mcp_servers.smara_computer.args": (["--native-computer"] if getattr(sys, "frozen", False) else ["-m", "smara.native_computer"]),
        "mcp_servers.smara_browser.command": sys.executable,
        "mcp_servers.smara_browser.args": (["--native-browser"] if getattr(sys, "frozen", False) else ["-m", "smara.native_browser"]),
    }
    if os.name == "nt":
        # Explicit MXC selection fails if it is unavailable: never fall back
        # to restricted tokens, whose proxy variables do not confine sockets.
        # The actual command/exec gate verified writes, TCP/UDP/IPv6,
        # descendants, junction escape and PTY lifecycle on this backend.
        settings["windows.sandbox"] = "mxc"
        settings["features.prefer_mxc"] = False
    # The PDF checker must not hand a model that reads text only a command for making page pictures.
    from urllib.parse import urlparse as _urlparse
    from .native_provider import model_sees_pictures
    sees = model_sees_pictures(adapter.endpoint.model, _urlparse(adapter.endpoint.base_url).hostname == "api.sarvam.ai")
    settings["mcp_servers.smara_readers.env.SMARA_MODEL_SEES_PICTURES"] = "1" if sees else "0"
    window = adapter.endpoint.effective_context_window
    if window:
        settings["model_context_window"] = window
    settings["model_auto_compact_token_limit"] = COMPACT_CONTEXT_TOKENS
    if interactive:
        # Chats answer at low reasoning: measured on GLM-5.3, a one-line reply took 1.3-1.8 s with ~130 hidden reasoning
        # tokens at the provider default, 0.9-1.1 s and none at low. Background tasks keep the default for harder work.
        settings["model_reasoning_effort"] = "low"
        # The engine runs a set of helper programs per loaded chat and closes them once the app has let go of the chat and it
        # has been idle this long. Long enough to switch back and forth, or to sign in on Smara's browser, without a restart.
        settings["thread_unload_delay_secs"] = CHAT_UNLOAD_DELAY_SECONDS
    # Smara's short base prompt instead of the generic 21 KB Codex CLI coding prompt (sent with every message).
    from .native_prompt import write_base_prompt
    settings["model_instructions_file"] = str(write_base_prompt(home))
    # The clock and explicit document/image analysis are standard tools.
    # Local memory/academic readers still require project opt-in; document
    # uploads remain separately approval-gated by the native core.
    settings.update({
        "mcp_servers.smara_readers.env.PYTHONIOENCODING": "utf-8",
        "mcp_servers.smara_readers.env.PYTHONUTF8": "1",
        "mcp_servers.smara_readers.required": True,
        "mcp_servers.smara_readers.startup_timeout_sec": 30,
        # A bounded OCR job includes submission, polling and result retrieval;
        # its transport must outlast those bounded phases to preserve its ID.
        "mcp_servers.smara_readers.tool_timeout_sec": 90,
        # Answered without a card unless the address could carry something from this PC (native_addresses).
        "mcp_servers.smara_readers.tools.fetch_url.approval_mode": "prompt",
        "mcp_servers.smara_readers.tools.document_ocr.approval_mode": "prompt",
        "mcp_servers.smara_readers.tools.image_analyze.approval_mode": "prompt",
        "mcp_servers.smara_readers.tools.outreach_draft.approval_mode": "prompt",
    })
    # MCP children inherit vault/settings paths, never secret values.
    from .native_profiles import state_path
    settings["mcp_servers.smara_readers.env.SMARA_DESKTOP_STATE"] = str(state_path().resolve())
    settings["mcp_servers.smara_readers.env.SMARA_NATIVE_HOME"] = str(home.resolve())
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_readers.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    if os.getenv("SMARA_DESKTOP_CREDENTIALS"):
        settings["mcp_servers.smara_readers.env.SMARA_DESKTOP_CREDENTIALS"] = str(Path(os.environ["SMARA_DESKTOP_CREDENTIALS"]).resolve())
    if interactive and not browser_origins:
        # A chat with the owner always has a real browser (any public site; local and private addresses stay closed). Without
        # this the model fell back to driving the whole computer to open a web page. Click, type and key presses still ask first.
        from .native_browser import ANY_PUBLIC_SITE
        browser_origins = [ANY_PUBLIC_SITE]
    # One browser everywhere by default: Smara's own (bundled, nothing downloaded at run time, the same on every PC, and the
    # only one with saved site logins, one-time codes and hand-off). Microsoft's Playwright MCP needs Node.js and an npm
    # download, so it is an advanced choice: SMARA_BROWSER_ENGINE=playwright.
    wants_playwright = os.getenv("SMARA_BROWSER_ENGINE", "").strip().lower() == "playwright"
    npx = shutil.which("npx") if browser_origins and wants_playwright else None
    if browser_origins and npx:
        # The browser tool Codex users plug in: Microsoft's Playwright MCP, one plain tool per action.
        from .native_browser import configured_origins, ANY_PUBLIC_SITE
        from .native_playwright import settings as playwright_settings
        from .smara_bridge import find_browser
        settings.update(playwright_settings(npx, configured_origins(browser_origins), ANY_PUBLIC_SITE, workspace.resolve(),
                                            (home / "playwright-profile").resolve(), find_browser("auto")))
    elif browser_origins:
        # Smara's own browser tools, on the same engine as the hosted agent.
        from .native_browser import configured_origins, approval_mode as browser_approval, TOOLS as browser_tools
        configured_origins(browser_origins)
        browser_args = (["--native-browser"] if getattr(sys, "frozen", False) else ["-m", "smara.native_browser"])
        browser_args += ["--workspace", str(workspace.resolve())]
        for value in browser_origins:
            browser_args += ["--origin", value]
        settings.update({
            "mcp_servers.smara_browser.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
            "mcp_servers.smara_browser.env.SMARA_BROWSER_PROFILE": str((home / "playwright-profile").resolve()),
            "mcp_servers.smara_browser.enabled": True,
            "mcp_servers.smara_browser.command": sys.executable,
            "mcp_servers.smara_browser.args": browser_args,
            "mcp_servers.smara_browser.env.PYTHONIOENCODING": "utf-8",
            "mcp_servers.smara_browser.env.PYTHONUTF8": "1",
            "mcp_servers.smara_browser.required": True,
            "mcp_servers.smara_browser.startup_timeout_sec": 30,
            "mcp_servers.smara_browser.tool_timeout_sec": 45,
            "mcp_servers.smara_browser.default_tools_approval_mode": "prompt",
        })
        if not getattr(sys, "frozen", False):
            settings["mcp_servers.smara_browser.env.PYTHONPATH"] = str((source_root() / "src").resolve())
        for entry in browser_tools:
            settings[f'mcp_servers.smara_browser.tools.{entry["name"]}.approval_mode'] = browser_approval(entry["name"])
        if task_id:     # a background task's steps are filed under it in the activity log, as its app steps are
            settings["mcp_servers.smara_browser.env.SMARA_TASK_ID"] = task_id[:80]
    # The team tools (Smara the manager, hiring, standing rules, handing out jobs) in every chat. Changes to the
    # team always ask the owner first (approval mode "prompt"); reading the team and delegating do not.
    from .native_team import TOOLS as team_tools, approval_mode as team_approval
    settings.update({"mcp_servers.smara_team.enabled": True, "mcp_servers.smara_team.command": sys.executable,
        "mcp_servers.smara_team.args": (["--native-team"] if getattr(sys, "frozen", False) else ["-m", "smara.native_team"]) + ["--workspace", str(workspace.resolve())],
        "mcp_servers.smara_team.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
        "mcp_servers.smara_team.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_team.env.PYTHONUTF8": "1",
        "mcp_servers.smara_team.required": False, "mcp_servers.smara_team.tool_timeout_sec": 30,
        "mcp_servers.smara_team.default_tools_approval_mode": "prompt"})
    from .native_skills import root as skills_root
    settings["mcp_servers.smara_team.env.SMARA_AGENT_SKILLS_DIR"] = str(skills_root().resolve())  # one place for learned skills
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_team.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    if os.environ.get("SMARA_TEAM_DRYRUN_LOG"):   # evals only: hand-overs are recorded in this file, never queued
        settings["mcp_servers.smara_team.env.SMARA_TEAM_DRYRUN_LOG"] = os.environ["SMARA_TEAM_DRYRUN_LOG"]
    if task_id:     # jobs handed out by this background task are recorded as its own, so it can wait for their reports
        settings["mcp_servers.smara_team.env.SMARA_TASK_ID"] = task_id[:80]
    for entry in team_tools:
        settings[f'mcp_servers.smara_team.tools.{entry["name"]}.approval_mode'] = team_approval(entry["name"])
    # The client desk (client book, filings, messages, learn-once routines): defined here but switched off, and switched on only in the
    # chats and jobs of the client-relations employee (native_hire.engine_config), so nobody else carries its tools on every step.
    from .native_crm import TOOLS as crm_tools, approval_mode as crm_approval
    settings.update({"mcp_servers.smara_crm.enabled": False, "mcp_servers.smara_crm.command": sys.executable,
        "mcp_servers.smara_crm.args": (["--native-crm"] if getattr(sys, "frozen", False) else ["-m", "smara.native_crm"]) + ["--workspace", str(workspace.resolve())],
        "mcp_servers.smara_crm.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
        "mcp_servers.smara_crm.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_crm.env.PYTHONUTF8": "1",
        "mcp_servers.smara_crm.required": False, "mcp_servers.smara_crm.startup_timeout_sec": 30, "mcp_servers.smara_crm.tool_timeout_sec": 120,
        "mcp_servers.smara_crm.default_tools_approval_mode": "prompt"})
    for name in ("SMARA_CRM_DIR", "SMARA_ROUTINES_DB", "SMARA_CRM_FAKE_SEND", "SMARA_CRM_FAKE_REPORT", "SMARA_AUDIT_DIR"):
        if os.environ.get(name):      # tests and evals only: their own client book, routines, outbox and log
            settings[f"mcp_servers.smara_crm.env.{name}"] = os.environ[name]
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_crm.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    if task_id:
        settings["mcp_servers.smara_crm.env.SMARA_TASK_ID"] = task_id[:80]
    for entry in crm_tools:
        settings[f'mcp_servers.smara_crm.tools.{entry["name"]}.approval_mode'] = crm_approval(entry["name"])
    # The export desk (export invoices under the LUT, foreign payments, GSTR-1 file, EDF, tax set-aside): switched off here and on
    # only for the export desk employee and the CA firm's client desk (native_hire.engine_config, native_export.TEMPLATES).
    from .native_export import TOOLS as export_tools, approval_mode as export_approval
    settings.update({"mcp_servers.smara_export.enabled": False, "mcp_servers.smara_export.command": sys.executable,
        "mcp_servers.smara_export.args": (["--native-export"] if getattr(sys, "frozen", False) else ["-m", "smara.native_export"]) + ["--workspace", str(workspace.resolve())],
        "mcp_servers.smara_export.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
        "mcp_servers.smara_export.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_export.env.PYTHONUTF8": "1",
        "mcp_servers.smara_export.required": False, "mcp_servers.smara_export.startup_timeout_sec": 30, "mcp_servers.smara_export.tool_timeout_sec": 90,
        "mcp_servers.smara_export.default_tools_approval_mode": "prompt"})
    for name in ("SMARA_EXPORT_DIR", "SMARA_EXPORT_TODAY", "SMARA_AUDIT_DIR"):
        if os.environ.get(name):      # tests and evals only: their own desk and date
            settings[f"mcp_servers.smara_export.env.{name}"] = os.environ[name]
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_export.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    if task_id:
        settings["mcp_servers.smara_export.env.SMARA_TASK_ID"] = task_id[:80]
    for entry in export_tools:
        settings[f'mcp_servers.smara_export.tools.{entry["name"]}.approval_mode'] = export_approval(entry["name"])
    # The business book (stock, purchase, production, billing and GST): switched off here and on only for the employees who keep it
    # (native_hire.engine_config, native_books.TEMPLATES).
    from .native_books import runtime_settings as books_settings
    settings.update(books_settings(workspace, agent_label, task_id))
    # The owner's Odoo, only once they connected one in Settings > Connectors: reading runs, drafts follow the owner's mode, and
    # confirming, posting, payments and cancelling ask on a card every time (native_odoo). Nothing is added while none is connected.
    from .native_odoo import runtime_settings as odoo_settings
    odoo_config = odoo_settings(workspace, agent_label)
    if odoo_config and task_id:
        odoo_config["mcp_servers.smara_odoo.env.SMARA_TASK_ID"] = task_id[:80]
    settings.update(odoo_config)
    # Document tools (Word, Excel, PowerPoint, PDF, posters, and reading the owner's own files), built into Smara: no Office or
    # Python is needed on the PC. They write only new files inside the project folder, so they do not ask each time; file_replace, which puts one in place of the
    # owner's, does.
    from .native_docs import TOOLS as docs_tools, approval_mode as docs_approval
    settings.update({"mcp_servers.smara_docs.enabled": True, "mcp_servers.smara_docs.command": sys.executable,
        "mcp_servers.smara_docs.args": (["--native-docs"] if getattr(sys, "frozen", False) else ["-m", "smara.native_docs"]) + ["--workspace", str(workspace.resolve())],
        "mcp_servers.smara_docs.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
        "mcp_servers.smara_docs.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_docs.env.PYTHONUTF8": "1",
        "mcp_servers.smara_docs.required": False, "mcp_servers.smara_docs.startup_timeout_sec": 30, "mcp_servers.smara_docs.tool_timeout_sec": 90,
        "mcp_servers.smara_docs.default_tools_approval_mode": "approve"})
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_docs.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    for entry in docs_tools:
        settings[f'mcp_servers.smara_docs.tools.{entry["name"]}.approval_mode'] = docs_approval(entry["name"])
    # Video tools (voice lines, preview frames, MP4 reels), built into Smara: they use the PC's own Edge or Chrome, so nothing is
    # installed. New files go only into the project folder; a voice line sends its text to Sarvam, so that tool asks first.
    from .native_video import TOOLS as video_tools, approval_mode as video_approval
    settings.update({"mcp_servers.smara_video.enabled": True, "mcp_servers.smara_video.command": sys.executable,
        "mcp_servers.smara_video.args": (["--native-video"] if getattr(sys, "frozen", False) else ["-m", "smara.native_video"]) + ["--workspace", str(workspace.resolve())],
        "mcp_servers.smara_video.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
        "mcp_servers.smara_video.env.SMARA_MODEL_SEES_PICTURES": "1" if sees else "0",
        "mcp_servers.smara_video.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_video.env.PYTHONUTF8": "1",
        "mcp_servers.smara_video.required": False, "mcp_servers.smara_video.startup_timeout_sec": 30,
        # A 60-second reel takes a few minutes to make on an ordinary PC; three minutes of video stays well inside this.
        "mcp_servers.smara_video.tool_timeout_sec": 1500,
        "mcp_servers.smara_video.default_tools_approval_mode": "approve"})
    if os.getenv("SMARA_DESKTOP_CREDENTIALS"):
        settings["mcp_servers.smara_video.env.SMARA_DESKTOP_CREDENTIALS"] = str(Path(os.environ["SMARA_DESKTOP_CREDENTIALS"]).resolve())
    if not getattr(sys, "frozen", False):
        settings["mcp_servers.smara_video.env.PYTHONPATH"] = str((source_root() / "src").resolve())
    for entry in video_tools:
        settings[f'mcp_servers.smara_video.tools.{entry["name"]}.approval_mode'] = video_approval(entry["name"])
    if interactive or computer:
        # Chats always get the app tools; so do jobs handed to an employee and tasks from the phone. A task the owner adds on the
        # board has them when they ticked "may use my apps"; a routine, which runs with nobody watching, never does.
        # Either way every call still needs a live grant, the allowed-apps list and the one-at-a-time input lock.
        from .native_computer import selected, approval_mode, TOOLS as computer_tools
        # Always offered in interactive chats: every call re-checks the owner's grant, so without one each tool only returns the
        # instruction to switch control on, and granting later works in the same chat without a restart. A server that cannot start
        # is only fatal while a grant is actually active.
        granted = bool(selected(workspace))
        settings.update({"mcp_servers.smara_computer.enabled": True,
            "mcp_servers.smara_computer.command": sys.executable,
            "mcp_servers.smara_computer.args": (["--native-computer"] if getattr(sys, "frozen", False) else ["-m", "smara.native_computer"]) + ["--workspace", str(workspace.resolve())],
            "mcp_servers.smara_computer.env.SMARA_DESKTOP_STATE": str(state_path().resolve()),
            "mcp_servers.smara_computer.env.PYTHONPATH": str((source_root() / "src").resolve()),
            "mcp_servers.smara_computer.env.PYTHONIOENCODING": "utf-8", "mcp_servers.smara_computer.env.PYTHONUTF8": "1",
            "mcp_servers.smara_computer.required": granted, "mcp_servers.smara_computer.tool_timeout_sec": 60,
            "mcp_servers.smara_computer.default_tools_approval_mode": "prompt"})
        for entry in computer_tools: settings[f'mcp_servers.smara_computer.tools.{entry["name"]}.approval_mode'] = approval_mode(entry["name"])
        settings["mcp_servers.smara_computer.env.SMARA_AGENT_LABEL"] = (agent_label or "Smara chat")[:80]
        if task_id:
            settings["mcp_servers.smara_computer.env.SMARA_TASK_ID"] = task_id[:80]
    # Services the owner plugged in (Settings > Connectors). Every tool they offer asks the owner first.
    from .native_connectors import runtime_settings as connector_settings
    connector_config, connector_environment = connector_settings()
    settings.update(connector_config)
    # TOML rejects JSON's surrogate-pair escapes for non-BMP characters. Keep
    # Unicode literal so emoji/non-Latin workspace paths survive native parsing.
    argv = [part for key, value in settings.items() for part in ("-c", key + "=" + json.dumps(value, ensure_ascii=False))]
    from .native_secret_paths import profile_flags, untrusted_project_flags
    argv += profile_flags(":read-only" if read_only else ":workspace", runtime_home=home.resolve())
    argv += untrusted_project_flags(workspace.resolve())
    if phone_task:
        argv += PHONE_APPROVAL_FLAGS
    environment = dict(os.environ)
    environment["CODEX_HOME"] = str(home.resolve())
    from .native_originals import ENVIRONMENT as ORIGINALS, prepare as originals_record
    environment[ORIGINALS] = str(originals_record().resolve())      # the owner's files stay as they are while a command runs
    # Never inherit an ambient opt-in from an unrelated runtime/test process.
    environment.pop("SMARA_NATIVE_WORKTREE_WORKERS", None)
    if workers_enabled:
        environment["SMARA_NATIVE_WORKTREE_WORKERS"] = "1"
        # Isolated coding spawn/restore currently uses the maintained V1 path.
        argv += ["-c", "features.multi_agent_v2=false"]
    # Never give the executor the configured provider key. The model transport
    # holds it in memory and rejects unauthenticated loopback requests.
    secret_environment_name = re.compile(r"(?:API[_-]?KEY|ACCESS[_-]?KEY|(?:^|[_-])TOKEN(?:$|[_-])|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)
    for key in list(environment):
        if key in {"SMARA_SEARCH_PROVIDER", "SMARA_SEARCH_URL"} or secret_environment_name.search(key):
            environment.pop(key)
    # This fresh per-invocation token is required only by the local adapter;
    # restore it after the generic secret scrub removes ambient token values.
    environment["SMARA_NATIVE_WIRE_TOKEN"] = adapter.token
    environment.update(connector_environment)       # after the scrub: only the connectors' own tokens, by name
    return argv, environment


def handed_over(message) -> None:
    """A chat handed a job to an employee (team_delegate finished): the job follows what the owner said not to be asked about
    in that chat (native_full_auto). Read from the engine's own record of the tool call, never from what the model says."""
    try:
        params = message.get("params") or {}
        item = params.get("item") or {}
        if (message.get("method") != "item/completed" or item.get("type") != "mcpToolCall" or item.get("server") != "smara_team"
                or item.get("tool") != "team_delegate" or not params.get("threadId")):
            return
        from .native_outcomes import payloads
        from . import native_full_auto
        for value in payloads(item):
            if value.get("task_id"):
                native_full_auto.job_started(str(value["task_id"]), str(params["threadId"]))
    except Exception:  # noqa: BLE001 - a job without it asks as before
        return


def runtime_home() -> Path:
    explicit = os.getenv("SMARA_NATIVE_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    if os.getenv("SMARA_DESKTOP_STATE"):
        return Path(os.environ["SMARA_DESKTOP_STATE"]).resolve().parent / "native-runtime"
    app_data = Path(os.getenv("APPDATA", str(Path.home() / ".config")))
    return app_data / "Smara" / "native-runtime"


def active_profile(profiles: list[dict[str, Any]], active_id: str) -> dict[str, Any]:
    matches = [profile for profile in profiles if profile.get("id") == active_id]
    if len(matches) != 1:
        raise RuntimeError("Select one valid model profile in Smara Settings; native execution will not silently substitute a provider")
    return matches[0]


def print_smara_help() -> None:
    print("\nSmara integration commands (execution remains owned by the native engine):")
    print("  smara source-status                Show offline source/binary provenance")
    print("  smara --smara-tools [native args]   Add academic search and local project-memory readers")
    print("  smara --smara-workers [native args] Enable parent-directed isolated coding checkouts")
    print("  smara --smara-browser-origin URL   Opt in to an exact public DOM-browser origin (repeatable)")
    print("  smara background --help            Shared goal worker and bounded recurring wakes")
    print("  smara goals --help                 Persistent goals, continuation and Telegram controls")
    print("  smara voice --help                 Explicit Sarvam transcription and read-aloud audio")
    print("  smara changes --help               Review Git changes and explicitly stage/revert/undo")
    print("  smara pdf --help                   Local PDF preflight and explicit page PNG export (no model)")
    print("  smara memory status                Show Continuum readiness and local skills paths (no secrets)")
    print("  smara mail list                    Review local company-research drafts; send from Desktop Settings → Email")
    print("  smara tools-serve --workspace DIR  Serve Smara MCP tools on stdio")
    print("  smara settings                    Show native project/model/search setup (no secret values)")
    print("\nThis fork uses its own source-built binary, not an installed Codex. Integration")
    print("tools include the local clock and selected-file image/OCR analysis (uploads require approval).")
    print("Public web search is available when a protected search key is saved.")
    print("readers do not provide browser actions. DOM browser actions need explicit origin opt-in")
    print("and native confirmation. Experimental foreground app tools need user selection in Settings;")
    print("personal-browser profiles, unrestricted desktop control and unattended company writes remain unavailable.")
    print("Desktop interactive terminal requires the MXC sandbox: project writes, no network, streaming and Stop. If MXC is unavailable, no shell starts; there is no weaker fallback.")


def configure_protocol_stdio(input_stream, output_stream) -> None:
    # Frozen Python can ignore PYTHONIOENCODING and select a Windows codepage.
    # Native JSON-RPC always carries UTF-8 paths, messages and streamed output.
    for stream in (input_stream, output_stream):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="strict", newline="\n")


class ConnectorReload:
    """A connector signed in while the engine is running only works after the engine reconnects it.

    The engine saves connector sign-ins in one file in its home. When that file has changed, ask the engine to reconnect
    just before the owner's next message. (Adding or removing a connector restarts the engine instead.)"""

    PREFIX = "smara-connector-reload-"

    def __init__(self, home: Path):
        self.path, self.count = Path(home) / ".credentials.json", 0
        self.seen = self._stamp()

    def _stamp(self):
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return None

    def before(self, message: dict) -> str:
        """The request to send ahead of ``message``, or ""."""
        if message.get("method") != "turn/start":
            return ""
        stamp = self._stamp()
        if stamp == self.seen:
            return ""
        self.seen, self.count = stamp, self.count + 1
        return json.dumps({"id": self.PREFIX + str(self.count), "method": "config/mcpServer/reload"}) + "\n"

    def answers(self, message: dict) -> bool:
        return "method" not in message and str(message.get("id", "")).startswith(self.PREFIX)


def serve_bootstrap(input_stream=None, output_stream=None) -> int:
    """First stdin line is private launch configuration; subsequent lines are RPC.

    No session IDs, tool results or approvals are remapped. Native JSON-RPC is
    passed end-to-end so the Rust runtime remains the only session authority.
    """
    input_stream = input_stream or sys.stdin
    output_stream = output_stream or sys.stdout
    configure_protocol_stdio(input_stream, output_stream)
    config = json.loads(input_stream.readline())
    binary = native_binary(config.get("binary"))
    workspace = Path(config["workspace"]).resolve()
    from .native_provider import ChatEndpoint, ResponsesAdapter   # not at import: it loads httpx and an HTTP server (~130 ms) that settings calls never need
    endpoint = ChatEndpoint(config["base_url"], config["model"], config.get("api_key", ""), config.get("auth_header", "authorization"), config.get("context_window"))
    home = Path(config["home"]) if config.get("home") else runtime_home()
    search_enabled = config.get("tools_enabled") is not True and _search_credential_available()
    with ResponsesAdapter(endpoint) as adapter:
        options, environment = launch_options(adapter, home=home, workspace=workspace, tools_enabled=config.get("tools_enabled") is True, search_enabled=search_enabled, workers_enabled=config.get("workers_enabled") is True, browser_origins=config.get("browser_origins"), interactive=True)
        process = subprocess.Popen([str(binary), *options, "app-server", "--listen", "stdio://"],
            cwd=workspace, env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        from .native_goals import GoalStore
        goals = GoalStore(home / "native-goals.sqlite")
        owner = uuid.uuid4().hex
        activity_lock, output_lock, input_lock = threading.Lock(), threading.Lock(), threading.Lock()
        project_activity = NativeProjectActivity()
        # Every tool call and approval answer in this chat goes to the owner's local audit log (read-only watch).
        from .agent_audit import RuntimeAuditor
        from . import native_originals, native_views
        auditor = RuntimeAuditor(download_dir=workspace / ".smara" / "browser")
        from .native_codes import GivenCodes
        codes = GivenCodes()
        from .native_addresses import KnownAddresses
        addresses = KnownAddresses()
        ended = threading.Event()

        def write_output(line):
            with output_lock:
                output_stream.write(line)
                output_stream.flush()

        def activity():
            while not ended.wait(2):
                with activity_lock:
                    if project_activity.busy:
                        try:
                            goals.interactive(workspace, owner, True)
                        except (ValueError, OSError):
                            # The existing lease remains conservative until EOF.
                            pass

        threading.Thread(target=activity, daemon=True).start()
        reload_connectors = ConnectorReload(home)
        from .native_secret_paths import keep_profile
        from .native_backups import before_turn as back_up_files
        def forward_input():
            try:
                for line in input_stream:
                    message = json.loads(line)
                    if keep_profile(message):
                        line = json.dumps(message, ensure_ascii=False) + "\n"
                    if message.get("method") == "smara/shutdown":
                        # EOF enters the copied app-server's connection cleanup:
                        # it cancels threads and closes managed tool processes.
                        # TerminateProcess skips that cleanup on Windows.
                        return
                    if message.get("method") == "turn/interrupt" and adapter.memory is not None:
                        params = message.get("params") or {}
                        adapter.memory.cancel(params.get("threadId"), params.get("turnId"))
                    if message.get("method") in {"turn/start", "thread/resume", "command/exec"} and "id" in message:
                        with activity_lock:
                            try:
                                goals.interactive(workspace, owner, True)
                            except ValueError as exc:
                                write_output(json.dumps({"id": message["id"], "error": {"code": -32000, "message": str(exc)}}) + "\n")
                                continue
                            project_activity.request(message)
                    if message.get("method") == "turn/start":
                        back_up_files(workspace)       # whatever happens to a file, there is a copy
                    auditor.from_owner(message)
                    codes.answer(message)
                    with input_lock:
                        process.stdin.write(reload_connectors.before(message))
                        process.stdin.write(line)
                        process.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            finally:
                with contextlib.suppress(OSError):
                    process.stdin.close()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    process.terminate()
        def drain_errors():
            # The Rust runtime persists its own diagnostics. Do not forward
            # stderr to Desktop or logs: it can contain provider/private data.
            for _line in process.stderr:
                pass
        threading.Thread(target=forward_input, daemon=True).start()
        threading.Thread(target=drain_errors, daemon=True).start()
        changed_files = native_views.ChangedFiles()
        try:
            for line in process.stdout:
                message = json.loads(line)
                if reload_connectors.answers(message):
                    continue                    # our own request; the app never asked for it
                if changed_files.add(message):
                    line = json.dumps(message, ensure_ascii=False) + "\n"
                auditor.from_runtime(message)
                addresses.observe(message)
                native_originals.observe(message)
                handed_over(message)
                with activity_lock:
                    project_activity.observe(message)
                    if not project_activity.busy:
                        goals.interactive(workspace, owner, False)
                # A command that only looks at the PC or opens an app, and a screen step with nothing outward about it, are answered here: no card (docs/ASK_POLICY.md).
                from .native_ask_policy import auto_answer
                from .native_browser_control import current_mode
                from . import native_full_auto
                answered = auto_answer(message, current_mode(), workspace, codes, addresses,
                                       skips=native_full_auto.skips(thread_id=str((message.get("params") or {}).get("threadId") or "")))
                if answered:
                    response, kind = answered
                    auditor.auto_approved(message, kind)
                    with input_lock:
                        process.stdin.write(json.dumps(response) + "\n")
                        process.stdin.flush()
                    continue
                codes.question(message)
                write_output(native_views.add_summary(message, line))
            return process.wait()
        finally:
            if process.poll() is None:
                with contextlib.suppress(OSError):
                    process.stdin.close()
                try:
                    process.wait(timeout=45)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            ended.set()
            goals.interactive(workspace, owner, False)


def main(argv: list[str] | None = None) -> int:
    configure_protocol_stdio(sys.stdin, sys.stdout)
    configure_protocol_stdio(sys.stdin, sys.stderr)
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["mail"]:
        import argparse
        from .native_outreach import operate as outreach
        parser = argparse.ArgumentParser(description="Local company-research drafts and reviewed email status. Send from Desktop Settings → Email.")
        parser.add_argument("action", choices=["list", "connect", "reconcile"], default="list", nargs="?")
        parser.add_argument("--workspace", default=str(Path.cwd()))
        parser.add_argument("--id")
        params = parser.parse_args(args[1:])
        if params.action == "reconcile" and not params.id: parser.error("Reconcile requires --id")
        try:
            print(json.dumps(outreach({"action": params.action, "workspace": params.workspace, "id": params.id}), ensure_ascii=False, indent=2))
            return 0
        except (RuntimeError, ValueError, OSError) as exc:
            print(str(exc) if isinstance(exc, ValueError) else "Email state unavailable; inspect Desktop Settings → Email", file=sys.stderr)
            return 1
    if args[:1] == ["memory"]:
        if args[1:] not in ([], ["status"], ["--help"]):
            print("Use smara memory status; configure the protected key in Desktop Settings → Memory", file=sys.stderr)
            return 2
        from .native_memory import skills_roots, status as memory_status
        configure_protocol_stdio(sys.stdin, sys.stdout)
        print(json.dumps({"memory": memory_status(Path.cwd()), "skills_roots": skills_roots(Path.cwd())}, ensure_ascii=False, indent=2))
        return 0
    if args[:1] == ["pdf"]:
        from .native_pdf import main as pdf_main
        configure_protocol_stdio(sys.stdin, sys.stdout)
        return pdf_main(args[1:])
    if args[:1] == ["voice"]:
        from .native_voice import main as voice_main
        return voice_main(args[1:])
    if args[:1] == ["goals"]:
        from .native_goals import main as goals_main
        try:
            return goals_main(args[1:])
        except (RuntimeError, ValueError, OSError) as exc:
            print(str(exc) if isinstance(exc, ValueError) else "Goal service is unavailable; check local settings and the saved session", file=sys.stderr)
            return 1
    if args[:1] == ["changes"]:
        from .native_changes import main as changes_main
        configure_protocol_stdio(sys.stdin, sys.stdout)
        return changes_main(args[1:])
    if args == ["settings"]:
        from .native_management import bootstrap
        configure_protocol_stdio(sys.stdin, sys.stdout)
        print(json.dumps(bootstrap(), ensure_ascii=False, indent=2))
        return 0
    if args[:1] == ["background"]:
        from .native_background import main as background_main
        return background_main(args[1:])
    if args[:1] == ["schedule"]:
        print("The separate scheduler is retired. Use smara background --help. Existing records remain untouched; do not restart the old worker.", file=sys.stderr)
        return 2
    if args and args[0] == "tools-serve":
        from .native_tools import main as tools_main
        return tools_main(args[1:])
    if args and args[0] == "browser-serve":
        from .native_browser import main as browser_main
        return browser_main(args[1:])
    browser_origins = []
    while "--smara-browser-origin" in args:
        position = args.index("--smara-browser-origin")
        if position + 1 >= len(args):
            print("--smara-browser-origin requires one public origin URL", file=sys.stderr)
            return 1
        browser_origins.append(args[position + 1])
        del args[position:position + 2]
    tools_enabled = "--smara-tools" in args
    if tools_enabled:
        args.remove("--smara-tools")
    workers_enabled = "--smara-workers" in args
    if workers_enabled:
        args.remove("--smara-workers")
    if args and args[0] == "legacy":
        print("The old execution engine is retired. Use native Smara; historical data remains unchanged.", file=sys.stderr)
        return 1
    if args == ["source-status"]:
        manifest = source_manifest()
        try:
            manifest["binary"] = str(native_binary())
            manifest["built"] = True
        except RuntimeError:
            manifest["built"] = False
        print(json.dumps(manifest, indent=2))
        return 0
    try:
        binary = native_binary()
        # Help/version are offline and do not need a configured provider.
        if args in (["--help"], ["-h"], ["--version"], ["-V"]):
            environment = dict(os.environ)
            home = runtime_home()
            home.mkdir(parents=True, exist_ok=True)
            environment["CODEX_HOME"] = str(home)
            result = subprocess.call([str(binary), *args], env=environment)
            if result == 0 and args in (["--help"], ["-h"]):
                print_smara_help()
            if result == 0 and args in (["--version"], ["-V"]):
                print(f"Smara CLI {product_version()} (product release)")
            return result
        from .native_profiles import load_profiles, resolve_profile_key
        profiles, active_id, credentials = load_profiles()
        profile = active_profile(profiles, active_id)
        from .native_provider import ChatEndpoint, ResponsesAdapter
        endpoint = ChatEndpoint(profile["base_url"], profile["model"], resolve_profile_key(profile, credentials), profile.get("auth_header", "authorization"), profile.get("context_window"))
        with ResponsesAdapter(endpoint) as adapter:
            options, environment = launch_options(adapter, home=runtime_home(), workspace=Path.cwd(), tools_enabled=tools_enabled,
                search_enabled=not tools_enabled and _search_credential_available(), workers_enabled=workers_enabled,
                browser_origins=browser_origins, interactive=True)
            # The adapter belongs to this invocation. A detached shared daemon
            # must not retain its now-dead URL/token after the CLI exits.
            from .native_goals import project_activity
            with project_activity(Path.cwd()):
                return subprocess.call([str(binary), *options, "--no-daemon", *args], env=environment)
    except (RuntimeError, ValueError, KeyError, IndexError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
