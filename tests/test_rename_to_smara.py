"""The product is called Smara (it was Smara Desktop). An installed 0.2.43 must update in place under the new name, so the parts
of setup that make that work are checked here. The real run (an old installer, then the new one over it) is described in
docs/RENAME_TO_SMARA.md; this keeps the pieces it depends on from being edited away by accident."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAURI = ROOT / "apps" / "desktop" / "src-tauri"
CONF = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
HOOKS = (TAURI / "nsis-hooks.nsh").read_text(encoding="utf-8")


def test_the_visible_name_is_smara_and_the_app_identity_did_not_change():
    assert CONF["productName"] == "Smara"
    assert CONF["app"]["windows"][0]["title"] == "Smara"
    # Not renamed: the app's own data folders and the Store package are tied to it.
    assert CONF["identifier"] == "com.syntarus.smara.desktop"
    assert (TAURI / "Cargo.toml").read_text(encoding="utf-8").count('name = "smara-desktop"') >= 2   # the program file stays smara-desktop.exe


def test_the_installer_file_name_is_the_same_in_the_publish_script_and_the_release_check():
    name = f"{CONF['productName']}_" + "${version}_x64-setup.exe"
    assert name in (ROOT / "scripts" / "publish-desktop-update.ps1").read_text(encoding="utf-8")
    assert 'f"{product}_{version}_x64-setup.exe"' in (ROOT / "scripts" / "check_desktop_release.py").read_text(encoding="utf-8")


def test_setup_takes_over_the_old_folder_before_it_stops_the_helper_and_replaces_files():
    assert '!define SMARA_OLD_PRODUCT "Smara Desktop"' in HOOKS
    pre = HOOKS.split("!macro NSIS_HOOK_PREINSTALL")[1].split("!macroend")[0]
    assert pre.index("SMARA_KEEP_OLD_FOLDER") < pre.index("SMARA_STOP_HELPER")    # the helper is looked for in the OLD folder
    keep = HOOKS.split("!macro SMARA_KEEP_OLD_FOLDER")[1].split("!macroend")[0]
    assert "$INSTDIR == \"$LOCALAPPDATA\\${PRODUCTNAME}\"" in keep                  # a folder the person chose is not overridden
    assert "${MANUPRODUCTKEY}" in keep and "FileExists" in keep                     # only before the first run under the new name, and only a real install


def test_setup_removes_the_old_apps_entry_and_old_shortcuts_and_makes_the_new_ones():
    done = HOOKS.split("!macro SMARA_FINISH_RENAME")[1].split("!macroend")[0]
    assert re.search(r"DeleteRegKey SHCTX \"Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\\$\{SMARA_OLD_PRODUCT\}\"", done)
    assert "${SMARA_OLD_PRODUCT}.lnk" in done and "CreateShortcut" in done          # Start menu: old one out, new one in (setup makes none when updating)
    post = HOOKS.split("!macro NSIS_HOOK_POSTINSTALL")[1].split("!macroend")[0]
    assert post.index("SMARA_FINISH_RENAME") < post.index("CreateShortCut")
    assert "$DESKTOP\\${PRODUCTNAME}.lnk" in post
    un = HOOKS.split("!macro NSIS_HOOK_PREUNINSTALL")[1].split("!macroend")[0]
    assert "$DESKTOP\\${PRODUCTNAME}.lnk" in un and "$DESKTOP\\${SMARA_OLD_PRODUCT}.lnk" in un


def test_the_helper_watchdog_task_keeps_its_name():
    assert '!define SMARA_WATCHDOG_TASK "Smara Helper Watchdog"' in HOOKS
