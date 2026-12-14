# Smara in the Microsoft Store

Goal: one-click install with no blue "Windows protected your PC" box, like Hermes Desktop. Nothing here has been done in a Store account: no account was created and nothing was paid. This is what the code now supports and what only the owner can do.

## Why the Store removes the warning
A package that the Store publishes is signed by Microsoft when it is published (we upload it unsigned), so Windows trusts it and shows no SmartScreen box. No code-signing certificate is bought.

## What is in the code (this repo)
- `apps/desktop/store/AppxManifest.xml.template`: the Store package manifest. It declares the app as a normal Windows program (`runFullTrust`, needed because Smara runs a browser helper and works in folders the owner picks).
- `scripts/build-store-msix.ps1`: packs an installed or built Smara folder into an unsigned `.msix` with `makeappx` (Windows SDK). Needs the three identity values from Partner Center; there are no defaults. A trial pack with dummy values succeeded and the manifest was accepted.
- The in-app updater stays quiet in a Store copy (the Store updates it): a small `native_store_install` check, true when the program runs from `...\WindowsApps\`.

## Steps only the owner can do
1. **Partner Center developer account** (https://partner.microsoft.com/dashboard/registration, Windows and Xbox / Microsoft Store). Pick **Individual** unless a registered company is wanted.
   - Fee: Microsoft announced in Sep 2025 that individual registration is free in many countries, but some sign-up paths and regions still showed about USD 19 once. Confirm on the page you reach from India.
   - India eligibility and exact identity checks (government ID, a selfie, a payment method for verification): **not confirmed from what I could read**. The registration page says whether India is a supported country.
2. **Reserve the app name** "Smara" in Partner Center (the name must be free).
3. From **Product identity** copy three values: Package/Identity/Name, Package/Identity/Publisher (starts with `CN=`), and Publisher display name.
4. **Build the package** on this PC (after installing Desktop 0.2.xx normally, or from a release build):
   `.\scripts\build-store-msix.ps1 -IdentityName "<name>" -Publisher "CN=<id>" -PublisherDisplayName "<name>" -Version 0.2.xx -SourceDir "$env:LOCALAPPDATA\Smara"` (an install made before 0.2.44 is in `...\Smara Desktop`)
5. **Create the submission**: upload the `.msix`; fill the listing (description, screenshots, privacy-policy link `https://ai.syntarus.com/privacy`, age rating, category Utility or Productivity).
6. **Explain full trust** where the submission asks about restricted capabilities: "A Win32 desktop program packaged as MSIX. It runs a local browser helper and works in folders the user chooses, so it needs runFullTrust."
7. **Submit for certification.** Review time: usually days; I did not find an official figure. A first submission with full trust can be questioned: answer in Partner Center.

## Test before submitting (cannot be done from code alone)
Windows will not install an unsigned `.msix`. Sign a copy with a throw-away local test certificate (not the Store's) and install it on a clean Windows account. Things I expect to need checking, because a Store app runs in a package:
- **Files written under AppData** (`%APPDATA%\Smara`, `~\.smara-bridge`) may be redirected into the package's private area. Sign-in, the saved mode and the browser helper share files, so confirm they still see each other.
- **The helper's Windows scheduled task** ("Smara Helper Watchdog") and the setup hooks in `nsis-hooks.nsh` belong to the NSIS installer. In a Store copy they do not run at install; a Store uninstall will not remove a task the app made itself. A `startupTask` entry may be needed instead.
- **Updates:** the Store replaces the app; the in-app updater is off for these copies. Two update paths exist while both the direct installer and the Store are offered.
- **Signing in** goes through the same chat tap, unchanged.

### What was checked on 14 Dec 2026 (Desktop 0.2.41 folder, dummy identity, nothing signed or submitted)
- The first full pack **failed**: `makeappx` stopped with `0x8007007b` because python-docx ships an unzipped template folder holding a file literally named `[Content_Types].xml`, a name MSIX reserves. The script now drops that folder (only the zipped `default.docx` is used at run time) and stops with a clear message if the reserved name ever appears again. After the fix the pack succeeds: about 200 MB, 1,200 files.
- The in-app updater is already off in a Store copy (`native_store_install` in `native_main.rs`: the program runs from `...\WindowsApps\`).
- **Not done:** the Windows App Certification Kit (`appcert.exe`) and a trial install. Both need the package signed with a throw-away certificate trusted on the PC, which changes the PC's certificate store, so it is left for the owner on a clean Windows account.

## What the submission form asks for
- **Product name:** Smara (the manifest shows "Smara" as the display name; the identity values come from Partner Center and are kept outside this repo).
- **Restricted capability `runFullTrust`:** "Smara is a Win32 desktop program packaged as MSIX. It runs a local browser helper and works in the folders the user chooses, so it needs runFullTrust. It asks before anything that sends, pays or deletes."
- **Privacy policy URL:** https://ai.syntarus.com/privacy
- **Screenshots:** at least one 1366x768 or larger PNG; the UI preview (`npm run preview:ui`) renders the chat, plan card and "What Smara has learned" page from sample data.
- **Age rating, category (Productivity), price (free), markets, system requirements (Windows 10 1809 or later, x64):** answered in the form.
- **Certification notes for the tester:** the app opens on a welcome screen that asks the person to sign in to Smara (a tap-to-approve link sent to their own chat) or to add their own AI service. A tester needs one of the two, so the owner must give the Store testers a working way in (a test sign-in or a key) in this box; this is an owner decision and is not settled yet.

## After it is live
Point the website download button at the Store link (`ms-windows-store://pdp/?productid=<id>` or the web link) and keep the direct installer as a second link for people without the Store.
