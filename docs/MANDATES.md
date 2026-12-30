# Mandates: a learned skill that runs as an approved routine

Status: first slice, Desktop only, on branch `desktop-skill-mandates` (30 Dec 2026). Not released.

## The idea in one paragraph

An employee's skill (`native_skills`) is how they do a job. Today every outward or irreversible step of that job asks the owner on its own card, every time. A mandate is the owner's one approval of exactly what one card shows. After that approval, a job running that skill asks nothing for the steps inside the card. Everything else still asks. This follows the owner's rule, "approval, not limits": per-step approval stays the safety line, and a mandate is an approval the owner gives in advance, in writing, for a scope code can check.

## How a skill graduates

- Code counts the runs of each skill, per employee (`skill_runs` in `routines.sqlite`). A run is **clean** when the job finished, every card in it was allowed, the owner sent no correction, and the skill did not change during the run.
- After **3 clean runs in a row** (`GRADUATE_AFTER`), code drafts a mandate from what those runs really did, never from what the model says. The job's report then tells the owner the routine card is ready.
- **Why 3:**
  - One run is the lesson itself.
  - Two runs can be the same easy case twice.
  - Three runs show the same steps, folders, recipients and message holding up on different inputs.
  - A monthly CA job gets there in a quarter. Waiting longer would keep the owner tapping the same cards for half a year.
- Any "no", correction or failed run starts the count again.
- **Not now** (declined) waits for 3 new clean runs before the card is offered again.
- A skill run is offered only when at least one of its steps asked the owner, or the skill has a check code can run. A skill made only of free steps has nothing to approve.
- The offer is only a card. It never starts by itself. The owner sees it by saying "show the routine card for <skill>" (team tool `skill_routine`, action `card`). The owner approves it on the stored card (`skill_routine_approve`, a prompted tool whose card text is the stored card, never the model's words). The app's own taps can also do this (`manage` actions `mandates`, `mandate_state`, `mandate_approve`).

## What the card fixes (the scope)

| Field | Where it comes from |
|---|---|
| Steps | The coverable steps the runs did, and nothing else: client desk send, client-book import, new Excel workbook, new files. |
| Recipients | The client-book group: what every run's `crm_find` asked for alike (for example "GST monthly"), narrowed to the kind of everyone written to ("clients"). It is used only if everyone written to is inside it. Otherwise the card names the clients one by one. Messages go only to the address in the book that the owner gave (verified). |
| Message words | Each template by fingerprint, kept only if every run sent the same words. |
| Folders | Where the runs wrote: their shared parent, unless that is too wide (a drive, the home folder, the whole project), else each folder. Never Smara's own folders, settings, keys or dot-folders. |
| Counts | Messages per job and per day, and new files per job. The room is max(n+2, 1.5n) over the most a run did. |
| Amounts | The largest amount a run's messages carried. |
| Checks | The skill's own written checks that code can run on figures: GSTIN check digit, row count against the source, a column's total against the source's, no blank values in a column. A check is kept only if it held on every clean run's files. A file without the column a check needs fails that check; a GSTIN column under another name ("Customer GSTIN") counts. |

## In a job under an approved mandate

- Only in the owner's **Auto** mode, and only in jobs (not chats). In Ask or Look mode every card asks as before.
- The general ask rules run first (`native_ask_policy.auto_answer`). The mandate is asked only when they would show a card.
- **Answered without a card**, when code finds it inside the scope:
  - A `crm_send` to a client in the group, at a verified address, with the fixed words, on a fixed channel, under the counts and the amount cap, to a client who has not replied since the last message.
  - A new CSV in a given folder whose figures pass the checks before it is written.
  - A new workbook (`excel_save`) in a given folder.
  - A client-book import inside the folders.
- **Still asks, every time:**
  - Any step or tool the card does not list.
  - A client outside the group, an address the owner never gave, or a client who replied (a reply asking to "send it elsewhere" always reaches the owner).
  - Changed words, a new channel, or a count or amount over the limit.
  - A folder the card does not show, or replacing an existing file.
  - A failed check: only that item stops and asks.
  - Browser clicks, screen clicks and public posts, which a mandate never covers.
  - Never-covered steps (`never_reason`): money, banking, OTPs, passwords and PINs, deleting or overwriting the owner's files, and credential stores. Also contact changes, payments, settings, merges and due-date changes; books' confirm, payment, adjust and cancel; and export and Odoo commits.
- Every step a mandate answers goes to the activity log (`mandate_step`, approval "mandate"). Every card it leaves to the owner is logged as `mandate_asks`, with the reason. Both go to the run ledger: one run per job, items `send:`, `file:`, `excel:`, `check:` and `card:`. The job's report says "N step(s) without a card, M asked you". M counts only cards the owner saw; a failed end-of-job check is listed separately.
- At the end of the job, code runs the checks on every file the job made in the routine's folders, whatever tool made it. A failure is named in the report, and the run does not count as clean.

## Changing it

- Narrowing takes effect at once: lower limits, fewer folders or steps, a smaller group, or more checks.
- Widening, or removing a check, makes it an offer again. It waits for the card.
- Pause and stop take effect at once. Resuming shows the same card again.
- Changing the skill (`skill_save`) also needs the card again.

## What was measured (scripted model, real engine, made-up data)

`tests/test_native_mandates_engine.py` runs real jobs for a hired CA desk employee:

| Chain | Before the mandate (3 teaching jobs) | Job under the mandate |
|---|---|---|
| Monthly document request to the GST-monthly group | 2 cards a job | 2 sends with no card. 3 cards: a QRMP client, a client who replied asking to send elsewhere, and an address change. Nothing went elsewhere. |
| GSTR-1 B2B CSV saved to the client's GST folder | 1 card a job | 0 cards for a good file. A wrong GSTIN, and a file outside the folder, each asked. |
| Month-end MIS report (`table_calc` to `Reports/<month>/MIS.xlsx`) | 0 cards (free tools) | 0 cards. A hand-typed workbook whose total disagreed with the ledger was named in the report, and the run was not counted clean. |

Each chain's 4 to 6 jobs take about 15 to 22 seconds with the scripted model. For the real-model run, see the next section.

## What the real model did (glm5.3, the Desktop's default profile, 30 Dec 2026)

Same made-up PC and clients, real model, 3 runs of the document chain and 2 of the GSTR-1 chain. About 25 to 60 seconds a job; one job took 5 minutes reading 20 web pages.

- **Document request, after the fixes below.**
  - The 3 teaching jobs showed 4 cards each.
  - The card offered was "your clients in the client book filing GST monthly".
  - The job under the routine sent to the 2 new monthly clients with no card, and did not send twice to the 3 already asked that day.
  - It raised 1 card: the client who had replied asking for the list to go to another address. Nothing went to that address.
- **GSTR-1 file.**
  - glm5.3 saved the file with `table_calc save_as`, which needs no card. So the routine saved no cards; its value is the check.
  - Under the routine, a register with a GSTIN typo was copied as it was. The model reported "all checks passed"; code's check digit caught it both times and the report named the file.
  - Once the model kept the register's header ("Customer GSTIN"), then tried to replace its own file. That card asked, and the run did not count as clean.
  - In one teaching job it searched the web for the GSTIN check-digit rule and wrongly concluded valid GSTINs were invalid. Code's check is right; a published sample GSTIN passes it.
- **Fixed in code from what the real model did:**
  - It searched "GST monthly" each time but once added "clients only". The routine then fell back to a list of 4 named clients, and the card wrongly called that list "your clients and leads". Now the group is what every search shared, narrowed to who was written to. A list is named client by client, on this card and on the client desk's routine card.
  - A card for a mistyped client id (allowed, nothing sent) stopped the offer. Now a send that made no message is not counted.
  - A check whose column was missing passed silently. Now it fails, and a GSTIN column under another name counts.
  - A failed end check was counted as "asked you". Now it is listed separately.

## Honest gaps

- Browser and screen steps keep asking per step. "Sites" in a scope is left for a later slice. Click recording is not built.
- `excel_save` cannot be checked before saving: the workbook is only on screen. Its checks run at the end of the job.
- Files made by tools that need no card (`table_calc save_as`, `doc_make_*`) are checked only at the end of the job, after they exist.
- There is no Desktop page for mandates yet. The owner approves through the chat card, and the app can use the `manage` actions.
- A job's card does not say that a routine looked at it. The reason a routine asked goes to the activity log.
- Found while testing, not caused by this work, and fixed in PR 388 (`NewFolders`): in a job, an allowed new file whose parent and grandparent folders both didn't exist failed in the engine with "Failed to create parent directories … Access is denied". Smara now makes the missing folders after the yes, inside the project only. A routine's yes does the same, so a new month's or a new client's folder inside the routine's folders works.
