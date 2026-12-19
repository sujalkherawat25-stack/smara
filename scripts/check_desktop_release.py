"""Check a built Smara before it is published. Run from the repository root with the build venv:

    python scripts/check_desktop_release.py            (scripts/publish-desktop-update.ps1 runs it and stops on a failure)

1. The version is the same in every file that carries it, and the installer and its .sig for it exist.
2. The updater signature verifies with the public key built into the app (tauri.conf.json), as the app itself will check.
3. The PC browser engine is one file: the server copy, the engine package copy, the app resource and the built resource.
4. PyInstaller packed THIS checkout's src/smara (the build venv can also see another checkout through its .pth files).
5. The packaged program runs without Python or a checkout: the browser helper answers 'status' (with an empty home, so it
   never reaches the live server or a real pairing) and the tool server lists its tools over JSON-RPC, in UTF-8.
Replaces verify_desktop_bundle.py, which probed a legacy executor (--python-bridge, version 0.1.8) that no longer exists.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "apps" / "desktop" / "src-tauri"
ENGINE_COPIES = [ROOT / "server" / "bridge" / "smara_bridge.py", ROOT / "src" / "smara" / "smara_bridge.py",
                 TAURI / "resources" / "browser" / "smara_bridge.py", TAURI / "target" / "release" / "resources" / "browser" / "smara_bridge.py"]
EXE = TAURI / "resources" / "smara-desktop.exe"
XREF = ROOT / "build" / "pyinstaller" / "smara-desktop"


class Checks:
    def __init__(self):
        self.failed: list[str] = []

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        print(f"  {'ok  ' if ok else 'FAIL'} {name}{': ' + detail if detail else ''}", flush=True)
        if not ok:
            self.failed.append(name)
        return ok


def versions() -> dict[str, str]:
    conf = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
    pkg = json.loads((ROOT / "apps" / "desktop" / "package.json").read_text(encoding="utf-8"))
    cargo = re.search(r'^version\s*=\s*"([^"]+)"', (TAURI / "Cargo.toml").read_text(encoding="utf-8"), re.M)
    return {"tauri.conf.json": conf["version"], "package.json": pkg["version"], "Cargo.toml": cargo[1] if cargo else "?",
            "release/VERSION": (ROOT / "release" / "VERSION").read_text(encoding="utf-8").strip()}


def verify_signature(installer: Path, pubkey_b64: str) -> str:
    """'' when the minisign signature Tauri wrote verifies, else why not."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    pub = base64.b64decode(base64.b64decode(pubkey_b64).decode().splitlines()[1])
    lines = base64.b64decode(Path(f"{installer}.sig").read_text(encoding="utf-8").strip()).decode().splitlines()
    sig = base64.b64decode(lines[1])
    algorithm, key_id, signature = sig[:2], sig[2:10], sig[10:]
    if key_id != pub[2:10]:
        return "signed with a different key"
    data = installer.read_bytes()
    message = hashlib.blake2b(data, digest_size=64).digest() if algorithm == b"ED" else data
    key = Ed25519PublicKey.from_public_bytes(pub[10:])
    try:
        key.verify(signature, message)
        trusted = lines[2].split("trusted comment: ", 1)[1].encode()
        key.verify(base64.b64decode(lines[3]), signature + trusted)
    except (InvalidSignature, IndexError) as e:
        return f"does not verify ({type(e).__name__})"
    return ""


def clean_env(home: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "PYTHONHOME", "SMARA_REPO_ROOT", "SMARA_DESKTOP_EXECUTABLE")}
    env["PATH"] = str(Path(env.get("SystemRoot", "C:/Windows")) / "System32")
    env["SMARA_BRIDGE_HOME"] = home              # the helper's pairing lives here: an empty folder, so nothing real is used
    env["SMARA_DESKTOP_STATE"] = home
    return env


def tool_server(exe: Path, workspace: str, env: dict) -> tuple[bool, str]:
    requests = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                                                                "clientInfo": {"name": "release-check", "version": "1"}}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}]
    out = subprocess.run([str(exe), "--native-tools", "--workspace", workspace, "--context-only"],
                         input="".join(json.dumps(r) + "\n" for r in requests), text=True, encoding="utf-8",
                         capture_output=True, timeout=120, env=env, cwd=workspace)
    replies = [json.loads(line) for line in out.stdout.splitlines() if line.strip().startswith("{")]
    tools = next((r["result"].get("tools", []) for r in replies if r.get("id") == 2 and "result" in r), None)
    if tools is None:
        return False, f"no tool list (exit {out.returncode}): {(out.stderr or out.stdout)[-300:]}"
    return bool(tools), f"{len(tools)} tools: {', '.join(t['name'] for t in tools[:6])}"


def main() -> int:
    c = Checks()
    print("Smara release check", flush=True)
    v = versions()
    version = v["tauri.conf.json"]
    c.add("one version everywhere", len(set(v.values())) == 1, ", ".join(f"{k} {x}" for k, x in v.items()))
    product = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))["productName"]
    installer = TAURI / "target" / "release" / "bundle" / "nsis" / f"{product}_{version}_x64-setup.exe"   # Tauri names it from productName
    if c.add("installer and signature built", installer.exists() and Path(f"{installer}.sig").exists(), installer.name):
        pubkey = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))["plugins"]["updater"]["pubkey"]
        why = verify_signature(installer, pubkey)
        sha = hashlib.sha256(installer.read_bytes()).hexdigest()
        c.add("signature verifies with the app's key", not why, why or f"sha256 {sha[:12]}")

    present = [p for p in ENGINE_COPIES if p.exists()]
    digests = {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:12] for p in present}
    c.add("browser engine copies are identical", len(present) >= 3 and len(set(digests.values())) == 1,
          ", ".join(f"{k} {d}" for k, d in digests.items()))

    xrefs = list(XREF.glob("xref-*.html"))
    if c.add("PyInstaller report present", bool(xrefs), str(XREF)):
        text = xrefs[0].read_text(encoding="utf-8", errors="replace").replace("\\", "/")
        mine = (ROOT / "src" / "smara").as_posix().lower()
        packed = {m.lower() for m in re.findall(r"[A-Za-z]:/[^\"'<> ]*?/src/smara(?=/)", text)}
        c.add("packed from this checkout", packed == {mine}, ", ".join(sorted(packed)) or "no src/smara paths found")

    if c.add("packaged program present", EXE.exists(), str(EXE.relative_to(ROOT))):
        with tempfile.TemporaryDirectory(prefix="smara-release-check-") as home:
            env = clean_env(home)
            out = subprocess.run([str(EXE), "--browser-bridge", "status"], text=True, encoding="utf-8", capture_output=True,
                                 timeout=60, env=env, cwd=home)
            c.add("browser helper starts from the package", out.returncode == 0 and "Not paired" in out.stdout,
                  (out.stdout or out.stderr).strip()[-200:])
            ok, detail = tool_server(EXE, home, env)
            c.add("tool server lists its tools", ok, detail)

    print(f"{'PASSED' if not c.failed else 'FAILED: ' + ', '.join(c.failed)}", flush=True)
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
