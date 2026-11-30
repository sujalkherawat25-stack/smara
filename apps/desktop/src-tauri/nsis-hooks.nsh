; The PC helper (`resources\smara-desktop.exe --browser-bridge`) keeps running after Smara quits, by design, and its
; Playwright driver (`resources\_internal\playwright\driver\node.exe`) holds files in the install folder. A Windows task
; ("Smara Helper Watchdog", every 5 minutes) starts the helper whenever it is not running. So before files are
; replaced or removed, setup pauses that task, then stops the helper, the background worker (`--native-goals`: phone
; tasks, routines) and everything they started (nsis-helper.ps1). The engine is copied near the end of setup, so with
; the task left on it could start the old helper in between, and setup stopped half-way: new window, old engine.
; The task is turned on again when setup ends, whether it worked or not. If setup itself is killed, the helper turns
; it on the next time it starts. The main window is left to Tauri's own running-app check.
; After an update the app starts the helper and the worker again.
!include LogicLib.nsh

!ifndef SMARA_WATCHDOG_TASK
  !define SMARA_WATCHDOG_TASK "Smara Helper Watchdog"
!endif
!ifndef SMARA_SHORTCUT
  !define SMARA_SHORTCUT "$DESKTOP\Smara Desktop.lnk"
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

!macro NSIS_HOOK_PREINSTALL
  !insertmacro SMARA_STOP_HELPER
!macroend

; Keep the desktop launcher explicit for the beta installer. Tauri creates the
; application files first; this hook adds a predictable shortcut for users.
!macro NSIS_HOOK_POSTINSTALL
  !insertmacro SMARA_RESUME_WATCHDOG
  CreateShortCut "${SMARA_SHORTCUT}" "$INSTDIR\smara-desktop.exe"
!macroend

; Remove only the shortcut created above when the user uninstalls Smara, and stop the helper so its files can go.
; The task stays paused: its program is being removed.
!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro SMARA_STOP_HELPER
  Delete "${SMARA_SHORTCUT}"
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
