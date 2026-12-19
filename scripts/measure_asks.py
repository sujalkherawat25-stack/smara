"""How many approval cards does the owner see on ordinary tasks? Runs the real engine with the real model on made-up data.

    python scripts/measure_asks.py --src <checkout whose src/ to run> --out <results.json> [--only name,name]

Each task runs in its own temporary "PC" (user folder, settings, audit log, bridge and skills folders), in the owner's Auto mode, and
every card the engine raises is answered Allow so the task can finish. The result for a task is the number of cards that reached the
owner, by kind, and the number answered by code without a card (read from the audit log). The model profile is read in this process
only (never printed or written); the owner's own app, files and sign-ins are not touched.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

TASKS = {
    "word_file": "Make a Word document called Meeting notes.docx in my Documents folder. Title: Team meeting. Three bullet points: budget review, hiring plan, next steps.",
    "excel_file": "Make an Excel file called Expenses.xlsx in my Documents folder with columns Item, Amount and three made-up rows, and a total at the bottom.",
    "pdf_file": "Make a one-page PDF called Notice.pdf in my Documents folder that says: Office closed on Friday.",
    "shell_look": "Using a PowerShell command, tell me how much free space each of my drives has and which 3 programs use the most memory right now.",
    "find_file": "Look through my Desktop, Documents and Downloads folders and tell me the names of any PDF files you find (just the names).",
    "open_app": "Open Notepad for me.",
    "open_file": "Open the file Meeting notes.docx in my Documents folder.",
    "browser_read": "Go to https://example.com and tell me what the page heading says.",
}


def owner_profile():
    """(base_url, model, key, auth_header, context) of the owner's own model profile, read in this process only."""
    from smara.native_profiles import load_profiles, resolve_profile_key
    profiles, active, credentials = load_profiles()
    profile = next((p for p in profiles if p.get("id") == "sarvam_glm"), None) or next(p for p in profiles if p.get("id") == active)
    return (profile["base_url"], profile["model"], resolve_profile_key(profile, credentials), profile.get("auth_header", "authorization"),
            profile.get("context_window"))


def run_task(name: str, text: str, src: Path, binary: Path, profile) -> dict:
    import scripted_engine as harness

    class RealEngine(harness.Engine):
        def __enter__(self):
            command = [sys.executable, "-u", "-c", "from smara.native_runtime import serve_bootstrap; raise SystemExit(serve_bootstrap())"]
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                            encoding="utf-8", env=self.env, cwd=src)
            threading.Thread(target=self._read, daemon=True).start()
            threading.Thread(target=self._drain, daemon=True).start()
            self._send({"binary": str(binary), "workspace": str(self.workspace), "home": str(self.runtime), "base_url": profile[0], "model": profile[1],
                        "api_key": profile[2], "auth_header": profile[3], "context_window": profile[4], "tools_enabled": True})
            self.request("initialize", {"clientInfo": {"name": "smara_ask_measure", "version": "1"}, "capabilities": None})
            self._send({"method": "initialized"})
            self.thread = self.request("thread/start", {"cwd": str(self.workspace), "approvalPolicy": "on-request"})["thread"]["id"]
            return self

    with tempfile.TemporaryDirectory(prefix="asks-", ignore_cleanup_errors=True) as folder:
        base = Path(folder)
        model = harness.ScriptedModel([])        # unused: the real model answers
        engine = RealEngine(base, model, owner="accept")
        engine.env["PYTHONPATH"] = str(src)
        documents = engine.user / "Documents"
        documents.mkdir(parents=True, exist_ok=True)
        (engine.user / "Desktop").mkdir(exist_ok=True)
        (engine.user / "Downloads").mkdir(exist_ok=True)
        (engine.user / "Downloads" / "price-list.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
        engine.workspace = documents
        if name == "open_file":
            from docx import Document
            Document().save(str(documents / "Meeting notes.docx"))
        (engine.state.parent).mkdir(parents=True, exist_ok=True)
        (engine.state.parent / "permission-mode.json").write_text(json.dumps({"mode": "normal", "updated": time.time()}), encoding="utf-8")
        started, error, final = time.time(), "", ""
        try:
            with engine:
                done = engine.say(text, timeout=420)
                final = str(done.get("status"))
        except Exception as exc:  # noqa: BLE001
            error = type(exc).__name__ + ": " + str(exc)[:200]
        cards = []
        for card in engine.approvals:
            params = card["params"]
            meta = params.get("_meta") or {}
            cards.append({"method": card["method"], "server": params.get("serverName", ""), "tool": meta.get("tool_name", ""),
                          "command": str(params.get("command") or "")[:160], "reason": str(params.get("reason") or "")[:120]})
        auto = []
        for path in sorted((base / "audit").glob("*.jsonl")) if (base / "audit").is_dir() else []:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                entry = json.loads(line)
                if entry.get("approval") == "auto":
                    auto.append({"action": entry.get("action"), "target": entry.get("target"), "asked": str((entry.get("detail") or {}).get("asked", ""))[:160]})
        made = sorted(p.name for p in documents.glob("*") if p.is_file())
        tools = sorted({i.get("tool") for i in engine.items if i.get("type") == "mcpToolCall"} - {None})
        return {"task": name, "cards_shown": len(cards), "cards": cards, "answered_by_code": len(auto), "auto": auto, "status": final, "error": error,
                "seconds": round(time.time() - started), "files_in_documents": made, "tools_used": tools, "tool_order": [i.get("tool") for i in engine.items if i.get("type") == "mcpToolCall"], "commands": [c.get("command", "")[:140] for c in engine.commands()]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", required=True, help="checkout whose src/ is run")
    parser.add_argument("--binary", default=str(Path.home() / "smara-release" / "native" / "dist" / "smara-native.exe"))
    parser.add_argument("--out", required=True)
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    src = Path(args.src).resolve() / "src"
    sys.path.insert(0, str(src))
    profile = owner_profile()                  # read once; never printed
    results = []
    for name, text in TASKS.items():
        if args.only and name not in args.only.split(","):
            continue
        result = run_task(name, text, src, Path(args.binary), profile)
        results.append(result)
        print(f"{name}: shown={result['cards_shown']} by_code={result['answered_by_code']} status={result['status']} {result['error']}", flush=True)
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
