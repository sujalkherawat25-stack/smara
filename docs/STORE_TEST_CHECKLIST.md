# Smara from the Microsoft Store: test checklist

Run this **once Microsoft approves** the package and it can be installed from the Store, on a Windows account that has never had Smara (a second account on the same PC is fine). Do not run it against the owner's everyday account.

A Store copy runs inside a package, so a few things behave differently from the direct installer. Tick each line and write down what you saw. Anything that fails goes back as a fix for the next version; do not work around it by hand.

## 0. Install
- [ ] Install from the Store page (not a downloaded file). The app opens from the Start menu as **Smara**.
- [ ] Settings shows the version that was submitted (0.2.45 or later) and no "Update available" button anywhere. The in-app updater must stay off: the program runs from `...\WindowsApps\`, and `native_store_install` turns the updater off there.

## 0b. The name (since 0.2.44 the direct installer is also called Smara)
The direct installer used to be called "Smara Desktop", so the two could be told apart in Start and Apps. Both are now "Smara". See `docs/RENAME_TO_SMARA.md`.
- [ ] On the clean test account only the Store copy is installed: Start shows one **Smara**, Settings, Apps shows one **Smara** whose publisher is the Store publisher, and no "Smara Desktop" anywhere (Start, Apps, Desktop, the folder `%LOCALAPPDATA%\Smara Desktop`).
- [ ] (Only if a direct-install copy is ever put on the same account as the Store copy: expect two "Smara" entries, one with an uninstall button in Apps and one from the Store. Tell them apart by right-click, Open file location: `WindowsApps` is the Store copy. Do not test this on the owner's own PC.)

## 1. Settings, chats and memory survive a restart (AppData redirection)
Windows may redirect writes under `%APPDATA%` into the package's private area. Smara keeps settings, chats and memory under `%APPDATA%\Smara` and `~\.smara-bridge`, and the browser helper shares some of those files.
- [ ] Add a model (Settings, Models, Advanced) or sign in; set the permission mode to something other than the default; send one message in a new chat.
- [ ] Close the app completely (also from the tray, if it shows one) and open it again. The model, the mode, the chat and its message are still there, with no welcome screen.
- [ ] Restart the PC, open the app: the same things are still there.
- [ ] Sign out and in again (if signed in): the browser helper and the app still agree on who is signed in (the helper is the part that reads `~\.smara-bridge`).

## 2. The helper's scheduled task
The direct installer creates a Windows scheduled task, "Smara Helper Watchdog". A Store install does not run the installer's hooks, and a Store uninstall will not remove a task the app made itself.
- [ ] After the first start and sign-in, open Task Scheduler: note whether "Smara Helper Watchdog" exists. If the app is meant to create it, confirm it points at the packaged program and is not duplicated after a restart.
- [ ] Uninstall from Settings, Apps. Check Task Scheduler again: the task must be gone, or the checklist result is "leftover task" and it goes back as a fix.

## 3. In-app updater stays off
- [ ] Settings, About / version area: no update check, no "Update and restart". Nothing in the logs about fetching an update feed.

## 4. Sign-in
- [ ] A new account: the welcome screen appears; Advanced, Use my own API key works (add a model, pick it next to the message box if it was not picked for you, send a message).
- [ ] Or the Smara sign-in: press Sign in, tap the link in WhatsApp or Telegram, tap Yes; the window carries on by itself. Memory shows "On with your Smara account".

## 5. Saving a file to Documents
- [ ] Ask Smara to make a Word file in a project folder inside Documents (for example "make a one-page price list as a Word document"). The file appears in Explorer, opens in Word, and is not only inside a hidden package folder.
- [ ] Ask it to make a PDF too and open that.
- [ ] A folder outside Documents (Desktop or another drive): add it as a project and repeat. Writes must land where Explorer shows them.

## 6. The PC link to the phone
- [ ] On the Store copy, turn on "Let Smara use this PC" (the PC link) and pair it with the WhatsApp/Telegram chat.
- [ ] From the phone, ask for a small job on the PC (for example "list the files in my Documents project folder"). It arrives, asks where it should, and the reply reaches the phone.
- [ ] Stop the job from the phone; it stops on the PC.
- [ ] Close the app: the phone is told the PC is off instead of hanging.

## 7. Approvals and plans (smoke)
- [ ] Ask for something with three separate parts. The plan card appears with Go / Not now; Go runs it; Stop everything stops it.
- [ ] Save a skill after a job ("Save how I did this"); it shows under More, What Smara has learned; Forget removes it.

## Result
Record the Store version, the Windows version, who ran it and the date at the top of the results, then list every failed line with what you saw. A failed line in sections 1, 2 or 6 blocks a wider rollout.
