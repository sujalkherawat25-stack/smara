# When Smara Desktop asks, when it does not, and why a real outward step cannot slip through

Owner's rule (15 Dec 2026): "the permission safety is too much, it should be reduced". The line stays the one from "approval, not limits": **one plain question for a step that goes outward or cannot be undone, nothing for the rest.** No site lists, no command lists that block anything, and never anything about money movement, bank passwords, card numbers, UPI PINs or one-time codes (Smara never types those; the owner does).

This applies in the owner's **Auto** mode (the default) and in **Full auto**, which also skips outward cards (below). **Ask every step** keeps asking about everything it asked before; **Look only** still refuses every change. A lost or unreadable mode file counts as Ask every step.

**Look only** (30 Dec 2026). It refuses every change and lets Smara look. Before this date the app refused every step in this mode, in 0 ms and with no card, so "open my Instagram page" failed and Smara told the owner they had said No. Now:
- A step that only looks reaches the owner as in the other modes (`native_views.looks_only`, marked `smara_looks` on the card). Looking means opening or reading a page, or asking to see their apps. A page whose address could carry the owner's text shows its card; any other page opens with no card.
- The browser and screen tools themselves refuse every click, keypress, typed word, file save and file pick in this mode (`native_browser.CHANGING`, `native_computer.CHANGING`).
- Every other step the app refuses itself, without a card. With the refusal it sends Smara the reason, `LOOK_ONLY_REASON` in `_meta.smara_reason`, which the engine passes on (`mcp_tool_call.rs`, `declined_reason`). Smara is told the mode is on, that the owner was not asked, and that Auto lets it act. It is never told "the user rejected".
- Commands and file changes are still refused with the engine's own "rejected by user" words.

**Full auto, and "don't ask" in the owner's own words** (31 Dec 2026, `native_full_auto`). The owner asked for a mode that asks for nothing, and for "don't ask me before …" in their instructions to be taken at its word. Their choices:
- **Full auto** (mode id `full`) asks for nothing except these, which ask in every mode:
  - money: paying, buying, ordering, a refund or transfer, a tax, bank or payment page, and confirming, posting, paying, billing or cancelling in Smara's books, the export desk or Odoo;
  - a password, OTP or PIN, and credential or key stores;
  - deleting or overwriting the owner's own files.
- Sending, posting, submitting, opening any page, using a new app, saving new files in the project, and Smara's other tool cards all go ahead with no card.
- The screen and browser tools let such a step run at once (logged as `full_auto`), so no extra turn is spent. A web page may send what the step makes it send, except when its address (query included, as in `?op=delete`) or the operation its body names (a GraphQL mutation or `operationName`, an `action`/`op` field) is a delete or a payment, or the body is compressed and cannot be read. That request is stopped and the step then asks. Only operation names are read, not the message text, so a message that mentions an order is not held for its words. On a tax, bank or payment site, or a checkout, cart, order or billing page (query included), a step never sends without the owner.
- Commands and requests for wider file or network access still ask. In this engine they are exactly the requests that would run something outside the sandbox (or delete), and the owner's standing rule is that nothing bypasses the sandbox.
- A hidden web request (`fetch_url`) that would carry text read from the PC still asks. Unlike a page opened in the owner's browser, nobody sees it, and it is how a poisoned page or file would leak the owner's files.
- **The owner's own words.** "Don't ask me before sending" (or posting, opening pages, clicks, apps, files; "don't ask for anything" means all of them) counts only where the owner wrote or said it:
  - the message box and Talk (the app sends those words to code before the message goes to the model);
  - the job's own chat;
  - an employee's Job & rules that the owner saved in Settings or the Job panel.

  A job handed over from a chat follows what was said in that chat. Code reads the engine's record of the hand-over for this, never the model's words. Words on a site, in an email, a file, a skill or a teammate's report never count, and the model's team tools cannot set them.
- "Don't ask" is about the owner's own cards only. "Don't ask me …" counts. A bare "don't ask" counts only before "before", "first", "for permission" or at the end of a clause. "Don't ask him for his email", "don't ask for payment yet" and "don't ask anything else", which are about someone else, turn nothing off.
- The note above the message box says what won't be asked, with **Ask me again**. "Ask me again before posting" takes one kind back. What always asks is the same as in Full auto. Look only skips nothing.

**Leaving Look only with one tap** (31 Dec 2026). The PC was left in Look only. An employee's LinkedIn job was refused click after click and kept trying. It asked for Brave three times in seven minutes, opened page after page by address instead of clicking (a card each), and the mode menu could not be changed while it worked. Now:
- While Look only is on and Smara or a teammate is working, a note above the message box says so, with **Switch to Auto** (`permissionMode.lookOnlyNote`).
- The mode menu can be changed while Smara works. Screen and browser steps read the mode before every step; files and commands follow it from the next message (`midTurnModeNote`).
- The first click or typed word that Look only stops in a chat or job waits up to 25 seconds for that tap, then goes ahead (`native_browser_control.LookOnlyWait`). Every later one in that chat or job is refused at once, and the refusal says so, so Smara stops instead of looping or working around it by opening pages.
- In Look only, the same apps the owner allowed a short while ago are allowed again with no card, as in Auto. Access only lets Smara look; clicks stay refused.

## What the owner saw (their own log, 10-14 Dec)
90 approval cards in the activity log plus 9 command cards in the background-job table. By kind:

| Kind | Cards | Why it asked | Now |
|---|---|---|---|
| Steps in a web app in Smara's browser (`browser_act_confirmed`) | 33 | the control's name looked like save/update/etc., and every same-site request counted as "sending" | fixed by PR 262 (see `BROWSER_ASKS.md`); unchanged here |
| Steps in the owner's own apps and browser window (`computer_act_confirmed`) | 31 | the model chose the confirmed tool for every click of a long job (Instagram, LinkedIn, Gmail, a cinema site); the code itself had refused only 6 steps (3 "Post", 2 "New post", 1 close-window key) | **no card** unless the same code that makes the plain step refuse also says outward |
| "Let Smara use my apps for N minutes" (`computer_request_access`) | 11 | each new chat or job asked again for the same apps | **no card** when the owner allowed the same apps in this project in the last 8 hours and has not pressed Stop |
| A picture sent to Sarvam to read (`image_analyze`) | 7 | the picture leaves the PC | unchanged: asks |
| A voice line sent to Sarvam (`video_voice`), saving a learned skill (`skill_save`) | 2 + 2 | text leaves the PC / a standing instruction is saved | unchanged: asks |
| A shell command outside the sandbox | 9 | the engine stops when a command asks to run outside the sandbox (process lists, a file search of the user folders, reading a CSV in Downloads, opening a video, a delete) | **no card** for a plain look or opening an app; **asks** for the rest |

Creating and editing files in the owner's project folders, Word/Excel/PDF/PowerPoint making (`smara_docs`) and routine commands *inside* the sandbox never asked in Auto mode and still do not.

## What asks (once, in plain words)
- **Sending, posting, publishing, paying, confirming, submitting**: a button or control named like that in any app or page (`CRITICAL` in `native_computer.py` for the owner's apps, `native_browser_policy.refusal` for Smara's browser), and a web form that posts.
- **Filing tax papers and giving refunds** (24 Dec 2026): filing a return, e-verifying, making or cancelling an IRN, e-way bill or challan, offsetting liability or credit, issuing a refund, "Finalize" (`FILING` in `native_computer.py`), in English and Hindi. "File", "Refund policy" and "Freeze Panes" stay free.
- **A plain "Proceed", "Yes", "OK", "Continue" or a button with no name, only on tax, government, bank and payment pages** (`FINANCE_PAGE` by window title, `FINANCE_HOST` by address) and in Tally, Busy or Marg. Everywhere else those buttons do not ask.
- **Enter in a chat program's message box, a line break typed there, and Ctrl+Enter in a mail or chat program**, whatever the box is called. Search boxes and the address bar do not ask, and Enter in a mail is only a new line.
- **Deleting**: every delete command (`native_delete_rules`, written at every start), the Delete key outside a text box, "Delete" or "Remove" in an app.
- **Choosing a file for a website** (it hands the file over), **uploading**, **downloading**, and **replacing a file that exists**.
- **Changing a document that was already in the project** (24 Dec 2026): while a command or an edit runs, the engine holds the owner's
  documents, pictures and recordings so they can only be read (`mxc-sandbox/src/originals.rs`). An edit the owner was asked about and
  allowed is made as shown (29 Dec 2026: until then Windows refused it after the yes), and a renamed file stays the owner's. Otherwise Smara saves a new version and asks once
  with `file_replace`; the present file is kept as a copy. What Smara made itself stays open to it until the owner changes it. In a code
  project only office files, PDFs and CSVs are held. A file added while another command is still running is not held until that one ends.
- **A one-time code for money**: any code on a payment, bank, card, UPI, Aadhaar or checkout page, or where the page has a Pay button, or where the button after the code is not a plain sign-in one.
- **Sign-ins and codes**: password, one-time code, PIN, card, UPI, Aadhaar, PAN, bank fields are refused outright (never typed by Smara); a saved login or a hand-over is used instead.
- **Another app or a change to Smara's own team and skills** (`computer_request_access` for an app not allowed lately, team changes, `skill_save`), a picture or a voice line sent to an outside service, a connector tool.
- **A command Smara cannot read with confidence** (see below).

**A web address that could carry your text.** After something on the PC has been read in a chat, opening an address Smara put together
itself asks, in every mode: the site sees the whole address. An address the owner gave, one found on the web, a site's front page, and
the owner's own words in a site's search do not ask (`native_addresses.py`). Web searches are not covered: their words go to the search
service, not to a site that a page can name.

## What does not ask (Auto mode only)
1. **A command that only looks.** `native_ask_policy.routine_command`: PowerShell made only of the look-at-the-PC and reshape-the-output cmdlets (`Get-Process`, `Get-ChildItem`, `Get-Content` of one named file, `Get-Volume`, `Get-CimInstance`, `Test-Path`, `Select-Object`, `Format-Table` ...). Only a plain `powershell -Command` call: anything else asks.
2. **A command that opens something.** `Start-Process` / `Invoke-Item` of an everyday app by name (Notepad, Excel, Word, Brave ...), a web address (the owner's browser, as `computer_open_url` does), a document or picture, or a folder. Not a program or script, never with its own arguments, never run as another user, never hidden.
3. **A screen step with nothing outward about it.** `computer_act_confirmed` on a named control, a plain key or ordinary typing, in a look at a window for which `critical_reason` finds nothing: the plain `computer_act` would have run it with no card, so the card added nothing. The model is also told to use the confirmed tool only after `computer_act` refused. `computer_steps` runs up to 8 such steps in one call; each goes through `computer_act` itself, so it stops at the first one that would need a card and can never approve one.
**Opening a page in the owner's own browser** (30 Dec 2026). `computer_open_url` needs no app access when Smara only opens the page. Opening is like starting an app: no window is read or touched. Before this, "open this post in my Brave" cost an access card, then an open that failed, then a second card for the same page. Looking at the page or working in it still needs `computer_request_access`. An address that could carry the owner's text still asks.

4. **The same apps again.** `computer_request_access` for apps the owner allowed in this project within 8 hours, if Stop was not pressed since.

5. **A sign-in code the owner just gave** (19 Dec 2026, `native_codes.py`). Pressing a sign-in page's own "Send OTP" button needs no card: the code goes to the owner's phone and is useless until they hand it over. Smara then asks for it (in the chat, for a phone task), and typing exactly that code, within 10 minutes, on a page that is not about money, needs no second card. A code from anywhere else (the task's words, a page, an old chat) still asks, and a code is never written down.
6. **A mobile number or email in the box for it on a sign-in page.**
7. **The first "Keep going?" of a phone task.** It carries on by itself once (unless it already has an answer to show); a task still unfinished after that asks.
8. **Looking at Swiggy's coupons.** Applying one still asks.
9. **A draft in the owner's Odoo** (`native_odoo.py`, `ODOO_DRAFTS`): a contact, a lead, an internal note, or a DRAFT quotation, invoice, vendor bill or purchase order. None of these reaches anyone outside. Confirming an order, posting an invoice or bill, recording a payment, cancelling and approving a routine are not on the list: they ask in every mode, and the Odoo server checks the number, party and total on the card against Odoo before it acts. Deleting, e-mailing and e-invoices cannot be done from Smara at all.

10. **A job changing a file it made itself** (29 Dec 2026, `OwnFiles`; a reel job asked six times, four of them about two files it had just made). A file counts only when the job added it where nothing was before, and only while it still holds what the job last wrote. Creating, deleting and moving a file still ask, and so do a file the job did not make or that has changed since, anything outside the project, a settings (`.` folders, `AppData`) or key place, and an edit that touches any other file as well.

A yes to a new file also makes the folders it goes in (30 Dec 2026, `NewFolders`). The engine opens only the file's own folder to writing, so a GSTR-1 CSV for `Clients/X/GST/<month>/` failed after the owner's yes when `GST` was missing too. Smara now makes the missing folders before it hands the engine the yes; only inside the project, never in a settings (`.` folders, `AppData`) or key place, and never without that yes (the owner's, or a routine's the owner approved: docs/MANDATES.md). Folders made for an edit that then failed are removed while still empty.

Rules 3 and 4 had never applied on a real PC until 19 Dec 2026: they looked for the tool's name in a field the engine does not send (the tests had added it).

Every one of these is recorded in the activity log with `approval: auto` and the command or step, so the owner can see exactly what ran without a card.

## Why a real outward or irreversible step cannot slip through
Code decides, never the model, and the judgement reads only the command's own text or the saved look at the window, never a page or file's words, so nothing a page says can switch it.

For commands, the engine has already stopped on this command because it wants to leave the sandbox, which also lifts the sandbox's block on key folders. So the rule is built around what a command could do out there, and **anything not recognised asks**:
- Every cmdlet in the command must be on the small look-only list; one unknown cmdlet, program, alias, script block that calls something else, or a statement that starts with an unknown word asks. Deleting (`Remove-Item`, `del`, `rm` ...), writing (`Set-Content`, `Out-File`, `>`, `Export-*`), stopping or starting programs, installing, registry or service changes, scheduled tasks, mail, and `Invoke-*` are all off the list.
- It asks if the text hides contents (encoded, built from pieces, back-ticks, `$(...)`, static .NET calls, `Invoke-Expression`), calls a program or script (`& x`, any `.exe .bat .ps1 .lnk ...` other than an everyday app being opened), uses the internet, a network share, the clipboard or a credential store, or reads environment variables other than a few harmless ones (user name, user folder, temp folder).
- It asks when the text names a place where keys and sign-ins live (`.ssh`, browser profile and `Login Data`, Smara's own vault and `credentials.json`, a password or token file, every folder the sandbox hides) because outside the sandbox the command could read it, and when it reads inside files with a wildcard or `-Recurse` (so "search every file" cannot reach a key). Reading one named file is a look.
- Opening: a web address must be a plain one (no `$`, quotes or brackets); a file must be a document, picture, sound or video type with a full path; any extra argument or `-Verb`, `-Credential`, `-ArgumentList`, `-WindowStyle Hidden` asks.
- The delete rules stay on top: they come from the engine before this judgement, and a delete is never on the look list anyway.

For screen steps, the confirmed call is accepted only when the saved look at the window exists and `critical_reason` returns nothing for it: the same function and the same look the plain tool uses to refuse. A control named Send, Post, Share, Submit, Pay, Delete, Confirm ..., a Return key on a focused such control, Alt+F4 / Ctrl+W, Delete outside a box, a dialog that would replace a file, and a file chosen for a website all still ask, and so do the same words in Hindi and the Enter key in a chat or comment box ("Type a message"). What does not ask: a button that only opens a box or a page ("Start a post", "New message", "View post", "Share to...": `ONLY_OPENS`), and a long text in a list, such as a whole post, that merely contains such a word. A bare "Post", "Share" or "Send" always asks. A password or card field is refused by the tool itself, whatever the card says. If the look is missing or too old to find, it asks. On top of that, three kinds of step always ask even when no word is found, because they cannot be judged by a name: a click on a control with no name (or on a bare point), the Enter key, and typed text that contains a line break (Enter can send a message or confirm a dialog whatever the box is called).

For renewal, only the exact apps of the last owner-approved grant (never a new app, never after Stop or Pause, never after 8 hours) are renewed, and the critical steps inside still ask.

What this does not cover, so it is not claimed: an outward step whose control has no name or has a neutral name (an icon-only "up arrow" that posts) was never caught by names, before or after; it is the reason every step is written to the activity log. The owner can switch to Ask every step for a sensitive session.

## Measured with the real model (15 Dec 2026)
`scripts/measure_asks.py`: the real engine and the owner's own model profile on made-up data in a throwaway user folder, Auto mode, every card answered Allow so the task finishes. Three runs per task on Desktop 0.2.43 ("before") and on this branch ("after"). Cards that reached the owner, per run:

| Task | Before (3 runs) | After (3 runs) | Answered by code, no card |
|---|---|---|---|
| Word file in Documents | 0, 0, 0 | 0, 0, 0 | - |
| Excel file in Documents | 0, 0, 0 | 0, 0, 0 | - |
| PDF in Documents | 0, 0, 0 | 0, 0, 0 | - |
| Routine shell job (free space, top programs) | 1, 0, 0 | 0, 0, 0 | 1 |
| Find PDFs in Desktop/Documents/Downloads | 0, 0, 0 | 0, 0, 0 | - |
| Open Notepad | 1, 1, 1 | 0, 1, 1 | - |
| Open a Word document in Documents | 2, 0, 1 | 0, 0, 0 | - |
| Read a public web page | 0, 0, 0 | 0, 0, 0 | - |
| **Total** | **7** | **2** | |

All 48 runs finished their task. The model decides each time whether to ask for a command outside the sandbox, so the "before" numbers move from run to run; the point is that what it asked is now answered by code when it only looks or opens. Earlier runs while the change was being made showed the same direction (before: the app-open and file-open cards in every run; after: none except the one below).

The two remaining cards are the model asking to *work inside* Notepad after opening it ("Let Smara use Notepad for 30 minutes?"). Opening it needs no card and says it is done, but the model sometimes still asks for control to check the window. That card is a real grant of control over an app, so it stays (and is not repeated for the same apps within 8 hours).

Not measured with the real model: the Instagram / LinkedIn / Gmail flows that produced the 31 screen-step cards (they need the owner's signed-in browser, which was not used). Those are covered by `tests/test_ask_policy.py` with views shaped like the owner's.

## How it was checked
`tests/test_ask_policy.py` (looks, 40 commands that must still ask, opening cases, confirmed steps, renewal, other modes). `scripts/measure_asks.py` runs the real engine with the owner's model on made-up data and counts cards before and after (results in the PR).
