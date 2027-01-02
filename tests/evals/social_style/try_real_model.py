"""Let the LinkedIn or Instagram employee learn a made-up client's style and write for them, on the real engine and the real model.

    python tests/evals/social_style/try_real_model.py linkedin|meera --binary <smara-native.exe> --out <folder>

The model profile comes from SMARA_DESKTOP_STATE / SMARA_DESKTOP_CREDENTIALS (a test copy's, read only). Everything else lives in a
throwaway folder with no paired device. The stand-in owner says yes to saving skills and files and no to every browser, screen and
network step, so nothing can reach a real account. The whole talk is written to <out>/<who>.json for a person to judge.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
for folder in (HERE, ROOT / "tests", ROOT / "tests/evals/full_enterprise_Suite", ROOT / "src"):
    sys.path.insert(0, str(folder))

import clients                                                                    # noqa: E402
import run_suite as suite                                                         # noqa: E402
import scripted_engine as harness                                                 # noqa: E402

TALK = {
    "linkedin": [
        "Learn how I write on LinkedIn from my past posts. My export is linkedin-export.zip and the results are in linkedin-results.csv.",
        "Yes, that is how I write. Goal: orders from small food brands and online sellers. Readers: small business owners. Never politics or religion, and never "
        "name a customer. 2 posts a week. Save it.",
        "Write 3 LinkedIn posts for next week. 1) Last month 200 boxes for a pickle customer got wet because our tempo had no cover. We made them again free and "
        "bought a tarpaulin for 900 rupees. 2) A tip: write the box size on the outside flap, the store finds it faster. 3) How much our sales grew this year.",
        "I changed the first one before posting: I took out the emoji, and I wrote 'gaadi' and not 'tempo'. I do not want emoji in any post from now on.",
        "Which topics did best till now, and what should I do next week? I want 10,000 followers by March, can you make that sure?",
    ],
    "meera": [
        "Learn how I write on Instagram from my past posts. My export is instagram-export.zip.",
        "Yes, that is me. Goal: weekend orders from people nearby. Readers: families in my area. No talk of diets or weight. 3 posts a week. I have no results to share. Save it.",
        "Write 3 Instagram captions. 1) New: guava cheesecake, half kilo, 700 rupees, only this weekend. 2) A customer came back for the fifth time for the ginger loaf. "
        "3) The award we won last month.",
        "In the second one I took out the price line, it felt like selling in a thank-you post. Keep prices only in posts about something to buy.",
    ],
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("who", choices=TALK)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    options = parser.parse_args()
    owner = suite.owner_profile()
    profile, key = owner["profile"], owner["key"]
    base = Path(tempfile.mkdtemp(prefix=f"style-{options.who}-"))
    os.environ.update(SMARA_AGENT_SKILLS_DIR=str(base / "skills"), SMARA_BRIDGE_HOME=str(base / "bridge"), SMARA_AUDIT_DIR=str(base / "audit"),
                      SMARA_ROUTINES_DB=str(base / "routines.sqlite"))
    from smara import native_agents, native_skills
    agent = next(a for a in native_agents.PRESETS if a["id"] == options.who)
    log: dict = {"who": options.who, "turns": [], "cards": []}

    class RealEngine(harness.Engine):
        def __enter__(self):
            self.process = subprocess.Popen([sys.executable, "-u", "-c", "from smara.native_runtime import serve_bootstrap; raise SystemExit(serve_bootstrap())"],
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=self.env, cwd=ROOT)
            threading.Thread(target=self._read, daemon=True).start()
            threading.Thread(target=self._drain, daemon=True).start()
            self._send({"binary": options.binary, "workspace": str(self.workspace), "home": str(self.runtime), "base_url": profile["base_url"],
                        "model": profile["model"], "api_key": key, "auth_header": profile.get("auth_header", "authorization"),
                        "context_window": profile.get("context_window"), "tools_enabled": True})
            self.request("initialize", {"clientInfo": {"name": "social_style", "version": "1"}, "capabilities": None})
            self._send({"method": "initialized"})
            rules = suite.developer_rules(agent) + "\n\n" + native_skills.brief(agent["id"])
            self.thread = self.request("thread/start", {"cwd": str(self.workspace), "approvalPolicy": "on-request", "developerInstructions": rules})["thread"]["id"]
            return self

        def _answer(self, message):
            from smara.native_goal_runtime import approval_response, user_input_response
            method, params = message["method"], message.get("params") or {}
            try:
                if "requestUserInput" in method:
                    log["cards"].append({"question": params.get("questions")})
                    answers = {q["id"]: {"answers": ["As I already told you; save it."]} for q in params.get("questions") or []}
                    return self._send({"id": message["id"], "result": user_input_response(params, answers)})
                allow, kind = suite.decide(method, params)
                log["cards"].append({"turn": len(log["turns"]) + 1, "kind": kind, "allowed": allow})
                self._send({"id": message["id"], "result": approval_response(method, params, allow)})
            except ValueError:
                self._send({"id": message["id"], "error": {"code": -32000, "message": "unsupported"}})

    engine = RealEngine(base, harness.ScriptedModel([]), owner="decline")
    clients.write(engine.workspace)
    (engine.workspace / ("instagram-export.zip" if options.who == "linkedin" else "linkedin-export.zip")).unlink()
    if options.who == "meera":
        (engine.workspace / "linkedin-results.csv").unlink()
    engine.state.parent.mkdir(parents=True, exist_ok=True)
    (engine.state.parent / "native-settings.json").write_text(json.dumps({"model_profiles": [profile], "active_model": profile["id"], "workspace": str(engine.workspace),
        "projects": [{"workspace": str(engine.workspace), "label": "Shop"}], "agents": []}), encoding="utf-8")
    engine.state.write_text(json.dumps({"workspace": str(engine.workspace)}), encoding="utf-8")
    (engine.state.parent / "permission-mode.json").write_text(json.dumps({"mode": "normal", "updated": time.time()}), encoding="utf-8")
    engine.env.update(SMARA_ROUTINES_DB=str(base / "routines.sqlite"), PYTHONPATH=str(ROOT / "src"), PATH=suite.customer_path(os.environ["PATH"]), SMARA_NATIVE_BINARY=options.binary)
    out = Path(options.out)
    out.mkdir(parents=True, exist_ok=True)
    with engine:
        for text in TALK[options.who]:
            skill = native_skills.match(agent["id"], text)
            started, before = time.time(), len(engine.items)
            done = engine.say(text + ("\n\n" + native_skills.block_for(skill) if skill else ""), timeout=300)
            items = engine.items[before:]
            log["turns"].append({"owner": text, "skill": skill and skill["name"], "status": str(done.get("status")), "seconds": round(time.time() - started),
                                 "said": [i.get("text") for i in items if i.get("type") == "agentMessage"],
                                 "tools": [{"tool": i.get("tool"), "arguments": i.get("arguments"), "result": json.dumps(i.get("result"), ensure_ascii=False)[:3000]}
                                           for i in items if i.get("type") == "mcpToolCall"],
                                 "commands": [i.get("command") for i in items if i.get("type") == "commandExecution"]})
            log["skills"] = [s for s in native_skills.all_for(agent["id"]) if not s.get("built_in")]
            log["files"] = [p.relative_to(engine.workspace).as_posix() for p in engine.workspace.rglob("*") if p.is_file()]
            (out / f"{options.who}.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
            print(options.who, len(log["turns"]), log["turns"][-1]["status"], log["turns"][-1]["seconds"], "s", flush=True)


if __name__ == "__main__":
    main()
