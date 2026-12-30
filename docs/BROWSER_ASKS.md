# When Smara's browser asks, and why a real submit cannot slip through

Rule from the owner: approve real outward steps, no site allowlists. A step in a signed-in web app (Calendar, Gmail, Docs, Sheets) that only looks, opens, picks or types runs without a card. The step that stores, sends, deletes or pays asks once and names the button.

## What changed (14 Dec 2026)
Before: while a routine `browser_act` ran, every non-GET request the page made was aborted, and any same-site one counted as the click "sending". Web apps talk to their own servers on almost every click (Google's APIs even read with POST), so a Calendar job raised 13 cards for opening the editor, picking a date and choosing a time.

Now (`NativeBrowser.judge_request`, `native_browser_policy.critical_label`):

| The page's own request | Verdict |
|---|---|
| a form being submitted (a page load by POST), or PUT, PATCH, DELETE | send: stopped, the model is told to use the confirmed tool, the owner is asked |
| carries text the model typed on this page (plain, URL-encoded or JSON-escaped), or a body that is compressed while anything has been typed | send |
| the address names a changing action (delete, remove, send, submit, create, insert, update, save, pay, order, ...) | send |
| goes to another site, or is plainly logging (`/log`, `gen_204`, `collect`, `csi` ...) | dropped, no question |
| anything else the same site asks (a read made through POST, a heartbeat with nothing in it) | background: let through |

The control's own name is judged first (`refusal`): send, pay, delete, post, confirm, submit and now **save, update, apply, book, reserve, invite, subscribe, donate, register, sign up** ask. "Discard", "Close without saving" and "Language & format" no longer ask (they drop an unsaved draft or change how a page looks). "Apply" on a filter or a sort runs (it only changes what the page shows); "Apply now", "Apply coupon" and "Save filter" still ask. A password, one-time code, card, bank or ID field and any file box still never go through a routine step.

Also fixed: the Drive picker's "Close picker" was called a password/sign-in field because Google's frame addresses carry `authuser=0`; only the host and path are looked at now, and "auth" is a whole word.

## Why this cannot be used to slip a real submit through
A real submit has to do at least one of these, and each is caught:
1. It is a labelled button (Save, Send, Delete, Pay, Post, Confirm ...): the step is refused as routine before it runs.
2. It carries what was typed: a message, an event, a filled form must contain the text the model entered, and that text is compared with the request body and address, in the three common spellings. Typing is always logged with its value.
3. It is a form post, or a PUT, PATCH or DELETE.
4. It names its action in the address.
The remaining case is an unlabelled control that changes something with no typed text and no action word in the address (for example an icon-only "archive" that POSTs an opaque id). That is a small, reversible change in the owner's own account, and every step is written to the owner's activity log with the control's name and the site. It is not a way to send a message, spend money or delete data, because those fall under 1 to 4. Typed text is forgotten when a new page is opened.
Writes are still aborted unless one of the verdicts above lets them through; a confirmed step (the owner's card) runs with writes allowed as before.

## Several steps in one call, and going on after a failure (18 Dec 2026)
`browser_steps` runs up to 8 routine steps from one model turn. Every step goes through the same code as `browser_act`: the owner's mode, the control's own name, the kind of field and the page's own requests are checked each time, and each step has its own line in the activity log. It cannot approve anything: at a step that sends, pays or deletes it stops and says to use `browser_act_confirmed`. It also stops when the page moves to another address, or when a button the model chose now has another name.

A routine step planned on an older look goes ahead only when the address is the same and the same control (role and name) is there exactly once, and a step already done from a look is never done again from it, so a call sent twice cannot add an item twice. An approved step runs only on a control the owner's card could name; a number the card could not name is refused, with the right number. A control missing from the latest look is never clicked unnamed, because its words could not be checked.

A failed step returns the page as it is now. A closed tab or window is said plainly; `browser_open` then opens a new window on the same profile.

## Cards in plain words
The approval card, the phone card and the Desktop job board show "Click the “Save” button on calendar.google.com ...", with the typed value where there is one. The words are written when the step asks, while the page is still on file, and stored with the request, so Desktop, the phone and Telegram read the stored words. If the page is gone anyway the card says what the step does ("Click control number 16 on a web page") and never the tool's name.

## Smara's own bar (18 Dec 2026)
The blue "Smara is working on this page" bar sits at the top centre of the page, where most sites keep their search. It lets clicks through, and its Stop button steps aside only while Smara itself presses (until the button is up, at most 1.5 s). Stop still works at every other moment.

## The same rule on Hosted

What a request does is read by one function in the shared engine (`request_effect` in `smara_bridge.py`), used by both apps. On Hosted
(`server/src/box/click_guard.py`) a click is only held back once the site knows the person (a saved sign-in, or one made through the
sign-in link) or has been given details of theirs; before that a click cannot commit them to anything. A held-back click becomes the
usual approval card, and runs once after a Yes. The button's words are not used for this, so any language or an icon is covered.

Limits: a change sent as a plain GET or over a WebSocket is not seen; a page's background worker is not started, so it cannot send around the check.
