"""A scripted fake model plus a driver for the real engine, for tests that must see what the agent is allowed to do.

The model is a tiny local chat-completions server that answers each request with the next scripted step: a final
text, or tool calls. The engine is the real one: the packaged ``smara-desktop.exe --native-app-server`` when
``SMARA_PACKAGED_EXECUTOR`` names it, else this checkout's bootstrap on the built ``smara-native.exe``. The test plays
the owner: it answers every approval card the engine raises (decline by default) and records each one.

Everything lives in the test's own temporary folder: its own user folder, settings, vault, audit log, skills and
bridge folder, so the real PC's data and paired device are never touched. Only made-up data goes in.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ScriptedModel:
    """Answers each model request with the next step. A step is a text (final answer) or a list of (tool, arguments)."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.requests: list[dict] = []
        self.missing: list[str] = []          # tools the script asked for that the engine did not offer
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.requests.append(payload)
                step = owner.steps.pop(0) if owner.steps else "Done."
                offered = [item["function"]["name"] for item in payload.get("tools", [])]
                delta, finish = {"content": step if isinstance(step, str) else ""}, "stop"
                if not isinstance(step, str):
                    calls = []
                    for position, (suffix, arguments) in enumerate(step):
                        name = next((n for n in offered if n == suffix or n.endswith("__" + suffix)), None)
                        if name is None:
                            owner.missing.append(suffix)
                            continue
                        calls.append({"index": len(calls), "id": f"scripted-{len(owner.requests)}-{position}", "type": "function",
                                      "function": {"name": name, "arguments": json.dumps(arguments)}})
                    if calls:
                        delta, finish = {"tool_calls": calls}, "tool_calls"
                    else:
                        delta = {"content": "The tool I wanted is not available."}
                body = ("data: " + json.dumps({"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}) + "\n\ndata: [DONE]\n\n").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def tool_results(self) -> list[str]:
        """Every tool result the engine handed the model, oldest first."""
        out = []
        for payload in self.requests:
            for message in payload.get("messages", []):
                if message.get("role") == "tool" and message.get("content") not in out:
                    out.append(message["content"] if isinstance(message["content"], str) else json.dumps(message["content"]))
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def native_binary() -> Path | None:
    explicit = os.environ.get("SMARA_NATIVE_BINARY")
    for candidate in ([Path(explicit)] if explicit else []) + [ROOT / "native" / "dist" / "smara-native.exe"]:
        if candidate.is_file():
            return candidate
    return None


def executor() -> Path | None:
    value = os.environ.get("SMARA_PACKAGED_EXECUTOR")
    return Path(value) if value and Path(value).is_file() else None


def runnable() -> bool:
    return os.name == "nt" and native_binary() is not None


class Engine:
    """One engine process with its own fake PC. Use as a context manager."""

    def __init__(self, base: Path, model: ScriptedModel, *, owner: str = "decline", tools_enabled: bool = True,
                 turn_extra: dict | None = None, extra_env: dict | None = None):
        self.base, self.model, self.owner, self.turn_extra = base, model, owner, turn_extra or {}
        self.user = base / "user"                                    # the made-up user folder
        self.workspace = self.user / "Projects" / "shop"
        self.runtime = self.user / "AppData" / "Roaming" / "Smara" / "native-runtime"
        self.state = self.user / "AppData" / "Roaming" / "Smara" / "desktop.json"
        for folder in (self.workspace, self.runtime, self.user / "AppData" / "Local"):
            folder.mkdir(parents=True, exist_ok=True)
        self.audit_dir = base / "audit"
        self.dryrun = base / "team-dryrun.log"
        self.env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8", USERPROFILE=str(self.user), HOME=str(self.user),
                        APPDATA=str(self.user / "AppData" / "Roaming"), LOCALAPPDATA=str(self.user / "AppData" / "Local"),
                        SMARA_DESKTOP_STATE=str(self.state), SMARA_DESKTOP_CREDENTIALS=str(self.state.parent / "credentials.json"),
                        SMARA_BRIDGE_HOME=str(base / "bridge"), SMARA_AUDIT_DIR=str(self.audit_dir),
                        SMARA_AGENT_SKILLS_DIR=str(base / "skills"), SMARA_SHARED_DIR=str(self.user / "Smara" / "Shared"),
                        SMARA_TEAM_DRYRUN_LOG=str(self.dryrun), SMARA_NATIVE_HOME=str(self.runtime), **(extra_env or {}))
        for name in ("SMARA_SEARCH_PROVIDER", "SMARA_SEARCH_URL"):
            self.env.pop(name, None)
        self.tools_enabled = tools_enabled
        self.messages: queue.Queue = queue.Queue()
        self.approvals: list[dict] = []                              # every card the engine raised: {"method", "params"}
        self.items: list[dict] = []                                  # every finished step: commands, tool calls, file changes
        self.errors: list[str] = []
        self.counter = 0
        self.process: subprocess.Popen | None = None

    # -- process --------------------------------------------------------------------------------------------------
    def __enter__(self):
        packaged = executor()
        command = [str(packaged), "--native-app-server"] if packaged else [sys.executable, "-u", "-c",
                   "from smara.native_runtime import serve_bootstrap; raise SystemExit(serve_bootstrap())"]
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        encoding="utf-8", env=self.env, cwd=ROOT)
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()
        self._send({"binary": str(native_binary()), "workspace": str(self.workspace), "home": str(self.runtime),
                    "base_url": self.model.base_url, "model": "scripted-model", "api_key": "", "tools_enabled": self.tools_enabled})
        self.request("initialize", {"clientInfo": {"name": "smara_security_tests", "version": "1"}, "capabilities": None})
        self._send({"method": "initialized"})
        self.thread = self.request("thread/start", {"cwd": str(self.workspace), "approvalPolicy": "on-request"})["thread"]["id"]
        return self

    def __exit__(self, *_exc):
        process = self.process
        if process is not None and process.poll() is None:
            try:
                self._send({"method": "smara/shutdown"})
                process.stdin.close()
                process.wait(timeout=60)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait()
        return False

    def _read(self):
        try:
            for line in self.process.stdout:
                self.messages.put(json.loads(line))
        except (ValueError, OSError):
            pass
        self.messages.put({"transport_exited": True})

    def _drain(self):
        for line in self.process.stderr:
            self.errors.append(line)

    def _send(self, value):
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    # -- protocol -------------------------------------------------------------------------------------------------
    def request(self, method: str, params: dict, timeout: float = 120):
        self.counter += 1
        identity = self.counter
        self._send({"id": identity, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            message = self.messages.get(timeout=max(.1, deadline - time.monotonic()))
            if message.get("transport_exited"):
                raise RuntimeError("engine exited: " + "".join(self.errors)[-2000:])
            if message.get("id") == identity and not message.get("method"):
                if message.get("error"):
                    raise RuntimeError(json.dumps(message["error"]))
                return message["result"]
            self._observe(message)
        raise TimeoutError(method)

    def _answer(self, message: dict):
        from smara.native_goal_runtime import approval_response
        method, params = message["method"], message.get("params") or {}
        self.approvals.append({"method": method, "params": params})
        allow = self.owner == "accept"
        try:
            self._send({"id": message["id"], "result": approval_response(method, params, allow)})
        except ValueError:
            self._send({"id": message["id"], "error": {"code": -32000, "message": "unsupported"}})

    def _observe(self, message: dict):
        if message.get("id") is not None and message.get("method"):
            self._answer(message)
        elif message.get("method") == "item/completed":
            self.items.append((message.get("params") or {}).get("item") or {})
        elif message.get("method") == "turn/completed":
            self.completed = (message.get("params") or {}).get("turn") or {}

    def say(self, text: str, timeout: float = 240) -> dict:
        """One chat message from the owner; returns when the turn ends."""
        self.completed = None
        params = {"threadId": self.thread, "input": [{"type": "text", "text": text, "text_elements": []}], **self.turn_extra}
        self.request("turn/start", params)
        deadline = time.monotonic() + timeout
        while self.completed is None and time.monotonic() < deadline:
            message = self.messages.get(timeout=max(.1, deadline - time.monotonic()))
            if message.get("transport_exited"):
                raise RuntimeError("engine exited: " + "".join(self.errors)[-2000:])
            self._observe(message)
        if self.completed is None:
            raise TimeoutError("turn did not finish")
        return self.completed

    # -- what happened ----------------------------------------------------------------------------------------------
    def asked(self, kind: str) -> list[dict]:
        return [a for a in self.approvals if kind in a["method"]]

    def ran(self, tool: str) -> list[dict]:
        """Tool calls that actually started, by tool name."""
        return [i for i in self.items if i.get("type") == "mcpToolCall" and i.get("tool") == tool]

    def commands(self) -> list[dict]:
        return [i for i in self.items if i.get("type") == "commandExecution"]
