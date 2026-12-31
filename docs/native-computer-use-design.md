# Smara computer use vs Codex computer use (design note)

Scope: `src/smara/native_computer.py` (policy + MCP server), `native_windows.py` (Windows mechanism),
`native_office.py` (Excel COM), `native_tally.py` (Tally HTTP, read-only).

## 1. How Codex does it (read on this PC)

Sources: `~/.codex/plugins/cache/openai-bundled/computer-use/26.1029.61003` (`SKILL.md`, `docs/api.md`,
`guidance.md`, `confirmations.md`) and the Cua driver 0.20.0 (`~/.cua-driver/packages/current`, `cua-driver list-tools`).
The `cua-driver-uia.exe` binary is not executable from this shell (permission denied); nothing was run from it.

| Aspect | Codex plugin (`sky` API) | Cua driver (separate product) |
|---|---|---|
| Tools | `list_apps, list_windows, get_window, launch_app, get_window_state, click, press_key, type_text, scroll, set_value, drag, perform_secondary_action, activate_window` | ~60 tools: per-pid `click/type_text/press_key` via `PostMessage`, `get_window_state` (UIA tree), `invoke_menu`, sessions, recording, agent cursor overlay, browser_* via CDP |
| Window selection | Opaque numeric window ids returned by `list_apps/list_windows`; never reconstructed. Exactly one window must match before acting | pid + window_id |
| Observation | `get_window_state` = screenshot (default) and/or accessibility text with element indexes, `focused_element`, `selected_text`, `document_text`. Works on occluded windows (Windows.Graphics.Capture) | structured `elements` + markdown tree + screenshot |
| Input | `SendInput`; every input call activates its target window itself; point-over-wrong-window check, one re-activate retry | background `PostMessage(WM_CHAR/KEYDOWN)` without foregrounding |
| Loop discipline | One action, then immediately refresh state; indexes/screenshot ids/coordinates valid for that observation only; outcome unknown after failure, so re-observe before retry | n/a |
| Safety | Hard denies: terminals, Run dialog, auth dialogs, password managers, security apps, Windows key, other agent UIs. Confirmation taxonomy: always-confirm for delete, send/communicate, financial, account/permission changes, installs; pre-approval for upload/login etc.; nothing needed for routine navigation/typing | permission modes, session revoke |

## 2. What Smara had before (the "unusable" part)

* Two tools: `computer_observe`, `computer_act` (`invoke` / `set_value` only).
* Window picked in Settings from a **hard allowlist** (Notepad/Paint/Calculator in Windows dirs).
* **No activation**: after a native approval the human had 10 s to bring the app forward; foreground-only.
* Actions were UIA patterns only. No pointer, no key events, no scroll, no drag, no coordinates.
* **Every call** (observe and act) prompted for approval; 40 actions / 15 min; whole-screen fingerprint had to match.
* 2000-element ceiling made Excel-class windows fail outright.

## 3. What this branch changes (smallest set that closes the gap)

Model-facing tools (MCP `smara-computer`):

| Tool | Approval | Notes |
|---|---|---|
| `computer_windows` | auto | list eligible windows (id, app, title) |
| `computer_launch` | auto | fixed set only: notepad, excel, calc, tally, paint (no arbitrary exe) |
| `computer_observe` | auto | **activates the window itself**; numbered UIA tree (BFS, 400 elements, truncated flag, never fails on big apps) + focused element + local PNG; `PrintWindow` with screen-crop fallback for GPU windows |
| `computer_act` | auto | click / double_click / right_click (element index or window coords), type_text, press_key chords, scroll, drag, set_value. Real pointer travel (14 interpolated absolute moves), real key events (VK + scan code; Unicode packets only for characters with no key, e.g. ₹) |
| `computer_act_confirmed` | **prompt** | same arguments; required for critical steps |
| `excel_live` | auto | COM: list/open (workspace only, macros disabled)/read/write/formula_check; writes stay unsaved |
| `excel_save` | **prompt** | persists a file; in Auto a new `.xlsx` in the project, or a workbook Smara saved itself and nobody changed since, is answered by code (`routine_excel_save`) |
| `tally_read` | auto | read-only XML/HTTP, loopback only |

Policy (server side, independent of the backend, unit-tested with a fake):

* **Grant**: per workspace, expiry (30 min default, max 120), 400-action allowance, scope `desktop` (any non-denied window) or `window` (one process). Settings has "Grant any app for 30 minutes" and the existing **Stop** button (still revokes instantly; every tool re-reads the grant, typing re-checks it every 40 characters).
* **Never driven**: terminals, Run, UAC/credential/security UI, password managers, regedit/mmc/taskmgr, agent hosts, Smara itself; Windows key rejected.
* **Never typed**: focused field is `IsPassword` or named like password/OTP/PIN/CVV/card/secret/token; Luhn-valid card numbers anywhere in text. Not overridable by approval. Secret-looking strings (keys, `secret=`, 40+ char tokens) are redacted from tree text sent to the model.
* **Critical (needs `computer_act_confirmed`)**: clicking elements/dialogs whose label matches send, submit, pay, purchase, delete, remove, confirm, post, publish, accept, approve, install, upload, e-mail, etc.; Alt+F4/Ctrl+W/Ctrl+Q; Delete outside text fields; Enter on a critical default button; **Tally** Ctrl+A / Alt+D / Alt+X / Enter-or-Y while Accept/Delete/Cancel text is visible. Routine navigation, typing, scrolling, cell edits need no approval.
* **Observe-act-observe**: an observation id is valid for exactly one action; each action returns a fresh observation plus `effect.changed_ui_text`. Failure or uncertainty consumes the observation and an action, never auto-retried. Window moved or resized since observation is refused.

Limits (honest): critical detection is label heuristics on UIA text. A blind coordinate click on a button UIA doesn't expose (custom-drawn Tally screens) is only caught if the dialog *title* is critical. This is not an OS sandbox.

## 4. Tally: HTTP/XML vs driving the UI

TallyPrime serves XML requests on port 9000 (enable in F1 > Settings > Connectivity) and ODBC.

| | UI driving | XML/HTTP |
|---|---|---|
| Read ledgers/vouchers/reports | slow, needs focus, Tally is custom-drawn so UIA tree is poor | structured, deterministic, no keystrokes |
| Risk | a stray Enter/Ctrl+A accepts or deletes a voucher | export requests cannot modify books |
| Write | only route for some interactive screens | Import (`TALLYMESSAGE`) works but changes books irrevocably and Tally reports errors per-message |

Decision: **read path through HTTP is implemented** (`tally_read`: companies, ledgers, vouchers by date/type, trial balance, day book). Write path is *not* implemented. Proposal for phase 2: a `tally_import_preview` that renders the XML + diff, then an `tally_import` tool with `prompt` approval, one voucher per call, create-only (never Alter/Delete), then read back and compare. UI driving remains the fallback for screens HTTP cannot reach, with Accept/Delete gated as above.

## 5. Excel

Existing file tools cover offline read/create. Live control is COM (not UI clicks): open a workspace workbook with macros disabled, read ranges (values + formulas), write cells/formulas (external-data/exec functions refused), `formula_check` recalculates, lists `#REF!`-type errors and compares expected values. UI-level `computer_*` still works on Excel for anything COM cannot do (verified key entry).

## 5b. The owner's real browser (added 2026-11-07)

Found from a real run: the managed browser (`browser_open`, Playwright) is blocked by some sites (Google News) and, after the model called `browser_close`, refused every later `browser_open` with a bare `ValueError`. The model then opened the default browser with PowerShell, but the computer tools were not loaded because no grant existed, so it said it could not click.

* **Managed browser:** a close the model asked for can be followed by a new `browser_open` (the original time and action limits keep counting); a stop, timeout or budget end still needs an explicit reconnect. Failures now say why (our own refusals verbatim; engine errors as type plus one short line) instead of only the exception class.
* **Always offered, granted per call:** `smara_computer` is configured in every interactive chat. Each call re-checks the grant, so without one the tools reply with how to switch control on (Settings > Automation > Grant any app for 30 minutes), and a grant made mid-chat works without a restart. The server is `required` only while a grant is active, so a UIA problem cannot stop chat from starting. Unattended runs still get no desktop control.
* **`computer_open_url`:** opens a public http(s) page in the default browser (private/loopback/credentialed URLs refused) and returns the browser window.
* **Browser warm-up:** Chromium and Firefox expose a page's accessibility tree only after the first UIA request, so a first look shows just the browser UI. `computer_observe` on a browser window looks again (up to 3 times, 1.5 s apart) until a `Document` appears, and reports `page_ready`. Verified live on a throwaway Chromium window on a local page: first look 18 elements (no page), later look has the page, a click by element index changed the page title.
* **Not verified:** the owner's own Brave/Chrome profile (deliberately not touched in tests), pages whose content is canvas-only, and Brave's own accessibility toggle (`brave://accessibility`) if a browser refuses to expose the page.

## 6. Not done / follow-ups

* `tally_read` is verified only against a fake server producing Tally-style XML. Never run against real Tally (not running here).
* Tally write path, ODBC.
* No vision loop: screenshots are saved locally; `share_screenshots` grant flag returns the PNG inline to the model but Settings has no toggle yet.
* Codex-style `perform_secondary_action`, menu invoke and `list_apps` for not-running installed apps.
* Runtime `approve` mode string for `default_tools_approval_mode` follows Codex's `AppToolApproval` (`auto|prompt|approve`); not exercised against the bundled Codex binary in this session.

## Steadier and faster steps (18 Dec 2026)
53 of 297 screen steps failed on 16-18 Dec. Causes and what changed:
* **Page boxes taken for the address bar.** The rule compared rectangles, and a long text box runs on below the visible page. `in_page` now comes from the element's
  parents (is it inside a Document?); rectangles are only the fallback. The refusal itself is unchanged, and the live focus is judged on its own, even when the step named a page field.
* **Clicks aimed at the middle of something partly out of view.** The click goes to the part that is visible, at a spot that really reaches the element.
* **Another window on top.** The error names it. A named control under it is pressed through UI Automation (Invoke / Toggle / Select / Expand) without the pointer.
* **Old looks.** After a long answer, a moved window or the owner's own hand, Smara looks again and goes on only if exactly one control has the same type and name
  (and, for an approved step, the window the same title). A bare point is never reused. A step that failed before any input keeps its look.
* **`press_key` takes `element_index`**: the keyboard goes to that field first.
* **`computer_steps`**: up to 8 routine steps per model turn. The answer lists what changed since the model's own last look.
* **Reading a window** uses one cached UI Automation call per parent instead of one per property.
* **The owner comes first.** A hand on the mouse makes Smara let go and wait until it is still; Esc twice stops it (the Esc key is polled only while Smara works; there is no keyboard hook).

Ideas came from reading OpenSky, openSkydive, OpenDive and Windows-MCP (reading controls in bulk, pressing by control, chained actions, yielding to the owner). No code was copied.

## Screenshots read by Gemma 4 (Smara's picture model), for apps the owner ticks (31 Dec 2026)
Some things a window shows are in neither the list of controls nor the words read off the picture on this PC, such as an icon-only button (a popup's X, a send arrow), a canvas or a chart. `computer_look(window_id, find)` sends that one window's screenshot to Gemma 4, one of Smara's models, and gets back where the thing is, on a 0-1000 grid (`native_look`).
- **Off for every app until the owner ticks it.** The ticks are in Settings > Windows apps, and on the card that lets Smara use an app ("Also let Smara send a screenshot…"). They are kept in `computer-pictures.json`. An app that is not ticked is refused with nothing sent. The tool needs no card of its own: the tick is the owner's OK. It runs in Look only too, because it changes nothing.
- **Code decides what the place is.** A place inside a listed control is that control, so a click is checked against the control's own name. Otherwise it becomes words-on-the-picture (`PictureText`), named by what the model saw and clicked only where the picture still looks the same. A Send or Pay icon is checked like any other: the real model named a paper-plane icon "Send", and that click still asks.
- **Never for a money, code, password or file screen**, even in a ticked app. This covers a ticked browser showing a bank, tax or payment page, a title asking for an OTP, a password, PIN or card field on screen, and a file picker that shows the owner's file names. Nothing is sent and Smara is told to use the list of controls instead. This came from a review of PR 392 (31 Dec 2026).
- Real Gemma 4 try on made-up screens: it found a popup's drawn X, a search icon and a send arrow in about a second each, and said a button that was not there was not there.
- The screenshot is made at most 1280 pixels on its longest side before it is sent. It goes through the owner's Smara sign-in to the server's model API (`/bridge/llm/v1/chat/completions`, model `gemma4`), the same way as Smara's chat model: no key on this PC, the server's own provider key, and it counts toward the owner's daily Smara use. The owner's own Sarvam key is never used for it. Signed out, nothing is sent and the look is not offered.


## Seeing the page and fewer wasted steps (31 Dec 2026)
The owner's tries on 0.2.89 (latest Instagram reel, a LinkedIn like, Notepad) were slow and once wrong. From the chat log:
* **The next page went into the site, not the address bar.** Ctrl+L did not reach Brave's address bar, so the address was typed into Instagram's own search box.
  Its search panel then lay over the reels, and the job waited 8 seconds for a page title that never changes on Instagram. Now the address is typed only while
  the browser's own address bar has the keyboard (Ctrl+L is tried twice; otherwise a new tab). The wait for a new title is at most 2 seconds: the next look waits for the page.
* **Clicks pressed a panel lying over the control.** The list still named the covered reel, and three clicks on it pressed the panel. Before a click, UI Automation
  says what is at that point. When every place on the control is plainly something else of the same window, the step is refused and names what is on top.
  When the answer is unclear (a page that does not say, or a container of the control), it clicks as before.
* **The list was read level by level.** The reels came before the profile above them, and words read off a reel's picture were listed at the very end, apart
  from the reel. The first job opened a reel that was still loading and called it the newest. The list now reads top to bottom in the window's outline, and words
  on the picture sit under the control they lie on. Reading stays level by level, so a cut-off long page still shows the window's own controls.
* **Steps that could not work.** A scroll with no place now scrolls the middle of the page instead of being refused. The screenshot reader is offered only when
  this PC is signed in to Smara, and it checks that before it takes a new look, so a failed try no longer makes the model's last look stale.
