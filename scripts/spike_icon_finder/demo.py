"""A safe trial of the icon finder (experiment). It opens one test page of its own in an empty browser profile, and uses the mouse only
after you type yes. The installed Smara, your browser profile and your files are not touched.

  python scripts/spike_icon_finder/demo.py --lab C:/Users/<you>/smara-spike-lab            look, find, ask, then one click
  python scripts/spike_icon_finder/demo.py --lab ... --off                                 the same with the experiment off"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent


def start_model(lab: Path, port: int):
    home = lab / "llamacpp-grounder"; models = home / "dl"
    command = [home / "bin/llama-server.exe", "-m", models / "UI-Venus-1.5-2B.Q8_0.gguf", "--mmproj", models / "UI-Venus-1.5-2B.mmproj-Q8_0.gguf",
               "--host", "127.0.0.1", "--port", port, "-c", 8192, "--temp", 0, "--no-webui", "-np", 1, "-ngl", 99]
    server = subprocess.Popen([str(part) for part in command], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    for _ in range(300):
        if server.poll() is not None: break
        try:
            if urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1).status == 200: return server
        except OSError: time.sleep(.2)
    server.kill(); raise SystemExit("The model did not start. Is another copy already running?")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lab", required=True, type=Path); parser.add_argument("--off", action="store_true"); parser.add_argument("--what", default="the printer icon")
    args = parser.parse_args()
    temp = Path(tempfile.mkdtemp(prefix="smara-icon-demo-")); (temp / "work").mkdir()
    os.environ.update(SMARA_BRIDGE_HOME=str(temp / "bridge"), SMARA_DESKTOP_STATE=str(temp / "state/desktop.json"), SMARA_AUDIT_DIR=str(temp / "audit"),
                      SMARA_AGENT_SKILLS_DIR=str(temp / "skills"), SMARA_ICON_FINDER="0" if args.off else "1")
    sys.path.insert(0, str(HERE.parents[1] / "src"))
    from playwright.sync_api import sync_playwright
    from smara import native_computer as nc, native_icon_finder, native_views
    server = browser = None
    playwright = sync_playwright().start()
    try:
        if not args.off: print("Starting the model on this PC ..."); server = start_model(args.lab, native_icon_finder.PORT)
        installed = sorted((Path(os.environ["LOCALAPPDATA"]) / "ms-playwright").glob("chromium-*/chrome-win*/chrome.exe"))
        if not installed: raise SystemExit("The test browser is missing")
        browser = playwright.chromium.launch_persistent_context(str(temp / "profile"), executable_path=str(installed[-1]), headless=False, no_viewport=True, args=["--window-size=1100,760"])
        page = browser.pages[0]; page.goto((HERE / "page.html").as_uri()); time.sleep(1.5)
        computer = nc.Computer(temp / "work")
        window = next(w for w in computer.backend.targets() if w["title"].startswith("Spike Shop Test"))
        nc.write_object(nc.grant_path(computer.workspace), {"id": uuid.uuid4().hex, "enabled": True, "scope": "window", "actions": 0, "created": time.time(), "expires": time.time() + 600,
                                                            "target": {k: window[k] for k in ("id", "pid", "created", "exe", "title")}})
        look = computer.call("computer_observe", {"window_id": window["id"]})
        print("\nWhat Smara lists today has no line for the icons under Tools:\n" + "\n".join(line for line in look["tree"].splitlines() if "Button" in line or "ADD" in line)[:900])
        if args.off:
            try: computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": args.what})
            except ValueError as error: print("\nExperiment off. Asking for the icon finder gives:", error)
            return
        began = time.perf_counter(); found = computer.call("computer_find_icon", {"observation_id": look["observation_id"], "what": args.what})
        print(f"\nAsked for {args.what!r}; answer in {time.perf_counter() - began:.1f} s:", {k: v for k, v in found.items() if k != "observation_id"})
        if not found.get("found"): return
        step = {"observation_id": look["observation_id"], "action": "click", "element_index": found["element_index"]}
        try: computer.call("computer_act", step); print("PROBLEM: it was clicked without asking")
        except ValueError as error: print("\nWithout your OK it is refused:", error)
        print("\nThe card you would see:\n" + native_views.describe("smara_computer", "computer_act_confirmed", step))
        if input("\nType yes to let the mouse move and click it once: ").strip().lower() != "yes": print("Nothing was clicked."); return
        computer.call("computer_act_confirmed", step); print("The page says this was clicked:", page.evaluate("(window.hits || []).at(-1) || 'nothing'"))
        time.sleep(2)
    finally:
        if browser: browser.close()
        playwright.stop()
        if server: server.kill()
        shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__": main()
