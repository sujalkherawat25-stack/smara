; The PC helper (`resources\smara-desktop.exe --browser-bridge`) keeps running after Smara quits, by design, and its
; Playwright driver (`resources\_internal\playwright\driver\node.exe`) holds files in the install folder. A Windows task
; ("Smara Helper Watchdog", every 5 minutes) starts the helper whenever it is not running. So before files are
; replaced or removed, setup pauses that task, then stops the helper, the background worker (`--native-goals`: phone
; tasks, routines) and everything they started (nsis-helper.ps1). The engine is copied near the end of setup, so with
; the task left on it could start the old helper in between, and setup stopped half-way: new window, old engine.
; The task is turned on again when setup ends, whether it worked or not. If setup itself is killed, the helper turns
; it on the next time it starts. The main window is left to Tauri's own running-app check.
; After an update the app starts the helper and the worker again.
;
; THE RENAME (Smara Desktop -> Smara). Setup keeps its folder, its Apps & features entry and its shortcuts under the product name, so
; a new name would look like a second program: a second folder, a second entry, and the old helper task still pointing at the old
; folder. These hooks make the new name an in-place update: setup installs into the folder the old one used, then removes the old
; Apps & features entry and the old shortcuts and creates the ones with the new name. Nothing in the folders where the owner's
; chats and settings live is touched (they are not under the install folder). See docs/RENAME_TO_SMARA.md.
!include LogicLib.nsh

!ifndef SMARA_WATCHDOG_TASK
  !define SMARA_WATCHDOG_TASK "Smara Helper Watchdog"
!endif
!ifndef SMARA_OLD_PRODUCT
  !define SMARA_OLD_PRODUCT "Smara Desktop"
!endif
!define SMARA_HOOKS_DIR "${__FILEDIR__}"

Var SmaraPaused

; Leaves the script's exit code on the stack. (The command stays short: this NSIS cuts strings at 1024 characters.)
!macro SMARA_RUN_HELPER MODE
  System::Call 'Kernel32::SetEnvironmentVariable(t "SMARA_INSTDIR", t "$INSTDIR\")'
  System::Call 'Kernel32::SetEnvironmentVariable(t "SMARA_TASK", t "${SMARA_WATCHDOG_TASK}")'
  nsExec::Exec `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\smara-helper.ps1" -Mode ${MODE}`
!macroend

!macro SMARA_RESUME_WATCHDOG
  Push $0
  !insertmacro SMARA_RUN_HELPER Resume
  Pop $0
  Pop $0
  StrCpy $SmaraPaused 0
!macroend

!macro SMARA_STOP_HELPER
  Push $0
  InitPluginsDir
  File "/oname=$PLUGINSDIR\smara-helper.ps1" "${SMARA_HOOKS_DIR}\nsis-helper.ps1"
  StrCpy $SmaraPaused 1
  !insertmacro SMARA_RUN_HELPER Stop
  Pop $0
  ${If} $0 == 3
    ; Still running: end now, with nothing changed, rather than half-way through the copy.
    !insertmacro SMARA_RESUME_WATCHDOG
    Abort "Smara's background helper could not be stopped. Restart your PC and try again. Smara's files were not changed."
  ${EndIf}
  Pop $0
!macroend

; An install made under the old name keeps its folder. The folder is only taken over when setup was not told another one (the
; default for the new name is still in place) and the new name has not been installed before.
!macro SMARA_KEEP_OLD_FOLDER
  Push $0
  Push $1
  ReadRegStr $0 SHCTX "Software\${MANUFACTURER}\${SMARA_OLD_PRODUCT}" ""
  ReadRegStr $1 SHCTX "${MANUPRODUCTKEY}" ""
  ${If} $0 != ""
  ${AndIf} $1 == ""
  ${AndIf} $INSTDIR == "$LOCALAPPDATA\${PRODUCTNAME}"
  ${AndIf} ${FileExists} "$0\${MAINBINARYNAME}.exe"
    ; Setup has already made the empty default folder; the last hook removes it again.
    StrCpy $INSTDIR $0
    SetOutPath $INSTDIR
  ${EndIf}
  Pop $1
  Pop $0
!macroend

; Setup has written the new entry: remove the old Apps & features entry and the old shortcuts, and create the new ones. Only an
; entry that points at the folder just installed into is removed.
!macro SMARA_FINISH_RENAME
  Push $0
  ReadRegStr $0 SHCTX "Software\${MANUFACTURER}\${SMARA_OLD_PRODUCT}" ""
  ${If} $0 != ""
  ${AndIf} $0 == $INSTDIR
    DeleteRegKey SHCTX "Software\Microsoft\Windows\CurrentVersion\Uninstall\${SMARA_OLD_PRODUCT}"
    DeleteRegKey SHCTX "Software\${MANUFACTURER}\${SMARA_OLD_PRODUCT}"
  ${EndIf}
  Pop $0
  ; Start menu: setup does not create shortcuts when it is updating, so the new one is made here, once the old one is found.
  ${If} $AppStartMenuFolder == ""
    StrCpy $AppStartMenuFolder "${STARTMENUFOLDER}"
  ${EndIf}
  ${If} ${FileExists} "$SMPROGRAMS\$AppStartMenuFolder\${SMARA_OLD_PRODUCT}.lnk"
    Delete "$SMPROGRAMS\$AppStartMenuFolder\${SMARA_OLD_PRODUCT}.lnk"
    CreateDirectory "$SMPROGRAMS\$AppStartMenuFolder"
    CreateShortcut "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro SetLnkAppUserModelId "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
  ${EndIf}
  Delete "$DESKTOP\${SMARA_OLD_PRODUCT}.lnk"
  ; The empty folder named after the new product (made by setup before the old folder was taken over) is not left behind.
  ${If} $INSTDIR != "$LOCALAPPDATA\${PRODUCTNAME}"
    RMDir "$LOCALAPPDATA\${PRODUCTNAME}"
  ${EndIf}
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SMARA_KEEP_OLD_FOLDER
  !insertmacro SMARA_STOP_HELPER
!macroend

; Keep the desktop launcher explicit for the beta installer. Tauri creates the
; application files first; this hook adds a predictable shortcut for users.
!macro NSIS_HOOK_POSTINSTALL
  !insertmacro SMARA_RESUME_WATCHDOG
  !insertmacro SMARA_FINISH_RENAME
  CreateShortCut "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
!macroend

; Remove only the shortcut created above when the user uninstalls Smara, and stop the helper so its files can go.
; The task stays paused: its program is being removed.
!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SMARA_STOP_HELPER
  Delete "$DESKTOP\${PRODUCTNAME}.lnk"
  Delete "$DESKTOP\${SMARA_OLD_PRODUCT}.lnk"
!macroend

; Setup ended before its last step (a file could not be written, or it was closed): turn the task back on.
Function .onInstFailed
  ${If} $SmaraPaused == 1
    !insertmacro SMARA_RESUME_WATCHDOG
  ${EndIf}
FunctionEnd

Function .onGUIEnd
  ${If} $SmaraPaused == 1
    !insertmacro SMARA_RESUME_WATCHDOG
  ${EndIf}
FunctionEnd
