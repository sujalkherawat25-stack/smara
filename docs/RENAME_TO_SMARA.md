# Rename: "Smara Desktop" is now "Smara"

Owner's decision (15 Dec 2026): "rename it to smara". First version with the new name: **0.2.44** (this change does not bump the version; the release PR does).

## What the owner sees

| Place | Before (0.2.43) | After (0.2.44) |
|---|---|---|
| Window title, taskbar, alt-tab | Smara Desktop | Smara |
| Start menu | `Smara\Smara Desktop` | `Smara\Smara` |
| Desktop shortcut | `Smara Desktop.lnk` | `Smara.lnk` |
| Settings, Apps (Apps & features) | Smara Desktop 0.2.43 | Smara 0.2.44 |
| Installer window and file name | `Smara Desktop_0.2.43_x64-setup.exe` | `Smara_0.2.44_x64-setup.exe` |
| Update bar | "Smara Desktop 0.2.44 is ready." | "Smara 0.2.44 is ready." |
| Audit log "who" label | Smara Desktop | Smara (this PC) (the phone side stays "Smara (Telegram)") |
| Messages from the PC to the phone, sign-in page, hosted chat text, website, `/windows` page | Smara Desktop | the Smara app / Smara for Windows |
| Install folder of an **existing** install | `%LOCALAPPDATA%\Smara Desktop` | **unchanged** (see below) |
| Install folder of a **new** install | `%LOCALAPPDATA%\Smara Desktop` | `%LOCALAPPDATA%\Smara` |

Not renamed on purpose: the app identifier `com.syntarus.smara.desktop` (the app's own data and the web view's data are keyed to it), the program file `smara-desktop.exe` (process name, helper task and Store package depend on it), the data folder `%APPDATA%\Smara` (never touched by setup), the scheduled task "Smara Helper Watchdog", environment variables `SMARA_DESKTOP_*`, and the chat words that start the download ("desktop", "smara desktop", ...).

## Why this needed work

Tauri's NSIS setup names everything after `productName`: the Apps & features key (`HKCU\...\Uninstall\<name>`), the install-folder key (`HKCU\Software\<publisher>\<name>`), the default folder, the shortcuts. A bare rename makes the new setup look at keys that do not exist, so it treats the PC as "never installed": a second install in `%LOCALAPPDATA%\Smara`, a second Apps & features entry, a second Start menu entry, and the helper task still pointing at the old folder (whose helper nobody stops). Also, when setup is run by the updater (`/UPDATE`) it **does not create shortcuts at all**, so the new Start menu entry would not appear either.

## What the update does now (`apps/desktop/src-tauri/nsis-hooks.nsh`)

The app's own updater runs the new installer as `Smara_0.2.44_x64-setup.exe /P /UPDATE /R` (checked in the plugin source). Setup then:

1. **Takes over the old folder** (`SMARA_KEEP_OLD_FOLDER`, first thing in the install step): if the old key `HKCU\Software\syntarus\Smara Desktop` names a folder that still holds `smara-desktop.exe`, the new name has never been installed, and setup was not given another folder (it is still on its default), the install goes into the old folder. It is done *before* the helper is stopped, so the helper and background worker are looked for (and stopped) in the old folder, where they run.
2. Stops the helper and worker, pauses "Smara Helper Watchdog", replaces the files, writes the new `Smara` Apps & features entry (version 0.2.44) and the new install-folder key (as before, the hooks turn the task on again at the end).
3. **Finishes the rename** (`SMARA_FINISH_RENAME`, after the files are in): deletes the old `Smara Desktop` Apps & features entry and old folder key (only if they point at the folder just installed into), deletes `Smara\Smara Desktop.lnk` and creates `Smara\Smara.lnk` (with the app's user-model id), deletes `Smara Desktop.lnk` from the Desktop and creates `Smara.lnk` (the old hook already put the desktop shortcut back on every update), and removes the empty `%LOCALAPPDATA%\Smara` folder that setup makes before the hook can redirect it.
4. Uninstall removes both shortcut names.

A folder the person chose themselves (`/D=...` or the folder page) is never overridden. Later updates find the new key and use it as before.

## Tested

The scratch run used the real Tauri-generated `installer.nsi` of 0.2.43 (from its build) and of the candidate, with stand-in names so nothing could touch the owner's install: product `Smara Desktop XT` / `Smara XT`, publisher key `syntarusxt`, Start menu folder `SmaraXT`, task `Smara Helper Watchdog XT`, a stub `smaraxt-desktop.exe` (a copy of `timeout.exe`), zlib compression. Only these names, the stub and the compressor differ from the real installers; the hook file and all other template code are the ones in this change. The owner's real registry was read through WMI before and after (outside this session's virtual view) and was identical.

| Run | Result |
|---|---|
| Old install in a scratch folder (1199 files), a fake helper process (`... --browser-bridge`) running from it, a scratch task pointing at it, a canary data file in `%APPDATA%`; then update with `/P /UPDATE /R` | Installed **into the old folder** (1 folder, no `Smara XT` folder left); one Apps entry `Smara XT 0.2.44` with the old folder as InstallLocation; old Apps entry and old folder key gone; one Start menu shortcut (`Smara XT.lnk`, target the new exe), old gone; one Desktop shortcut, old gone; helper process stopped; task still there, enabled, pointing at a file that exists; the engine file and `uninstall.exe` were replaced; canary untouched |
| Same, run a second time (0.2.44 over 0.2.44) | Still one entry, one shortcut, key unchanged |
| Uninstall the migrated install (`uninstall.exe /S`) | No entry, no shortcuts (menu and desktop), no files left in the folder |
| Old install in the **default** folder, the old Apps entry deleted beforehand, then update | Installed into the old default folder; one new entry; shortcuts swapped; uninstall removes it all |
| Fresh install of the candidate on a PC that never had it | `%LOCALAPPDATA%\Smara XT`, one entry, one Start menu and one Desktop shortcut; uninstall removes them |
| Update with an explicit `/D=other-folder` | Installed in that folder (not redirected); the old entry stays (two installs, by the person's own choice) |

The real candidate was also built and signed with the release key (`Smara_0.2.44_x64-setup.exe` plus `.sig`, output of `tauri build`), but not published and not installed on the owner's PC. The version-0.2.44 build was only a test build from this branch (the version is overridden on the command line; nothing in the repo is bumped).

## Not verified

- Pressing **Update and restart** in the real 0.2.43 app. That needs a feed that offers the candidate (a publish) and a real install to run it on. The installer arguments the plugin passes are the ones tested above.
- The installer's **window** (a person running the downloaded setup by hand, or the one-line install script, which opens it normally). The folder page then proposes `...\Smara`, but the hook still installs into the old folder when that proposal is accepted. Not run: it needs a person at the setup window.
- What happens to a **taskbar or Start pin**: the Start-menu pin of the old shortcut will point at a file that is gone (the person pins the new Smara); a taskbar pin points at the program file and keeps working, but may still say "Smara Desktop" until it is unpinned and pinned again. Not observed.
- Windows' "Installed apps" search result and Store coexistence on one account (see `docs/STORE_TEST_CHECKLIST.md`, section 0b).

## Notes for the release

- The server's update feed accepts any `*.exe` name made of letters, digits, spaces, dots, dashes and underscores (`server/src/desktop_updates.py`), so `Smara_0.2.44_x64-setup.exe` is valid; the old file can stay on the server. `latest.json` must name the new file (`scripts/publish-desktop-update.ps1` does).
- `scripts/publish-desktop-update.ps1` and `scripts/check_desktop_release.py` now expect `Smara_<version>_x64-setup.exe` (the check reads `productName` from `tauri.conf.json`).
- The hosted wording ("Smara for Windows", "the Smara app") changes with the next **server** release; the app update does not depend on it. The one-line install page text also changes with the server.
- A PC that was uninstalled long ago may still have the old install-folder key (stock Tauri leaves it). The hook only uses it if `smara-desktop.exe` is still in that folder, so a stale key never moves a new install.
- Going back (installing 0.2.43 over 0.2.44) is not supported and would create a second entry, as for any rename.
