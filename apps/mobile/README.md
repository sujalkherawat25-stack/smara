# Smara for Android

The same Smara people chat with on WhatsApp and Telegram, in its own app: one chat, a voice mode, and a few settings for the PC.
Kotlin and Jetpack Compose, Android 8 and newer.

| Screen | What it does |
| --- | --- |
| Sign in | Opens WhatsApp or Telegram with the code written; a tap on Yes there signs this phone in. |
| Chat | One conversation across every channel, approval buttons, files Smara sent, "Report this answer". The + sends photos, a new photo, any file (10 at a time, 20 MB each) and where the person is. |
| Voice | Tap and talk; Smara answers aloud and listens again. Yes or No is always a tap, never a guess from sound. |
| Settings | The PC (online, current work, stop, connect, disconnect), voice language, notifications, sign out, delete account. |

The server half is `server/src/phone` (routes under `/app/v1`). The phone's token reads and writes only its owner's chat, is kept
encrypted with a key in the Android Keystore, and is not backed up. Speech goes through `/bridge/stt` and `/bridge/tts`.

Files are uploaded one by one (`/app/v1/files`), then one message names them, so Smara reads them together. Photos over 4 MB are
made smaller on the phone. The location is read once, only after a tap on "My location", and is shown before it is sent; the app
never asks for it in the background.

## Build

JDK 17 and Android SDK 36.

```
./gradlew :app:testDebugUnitTest :app:assembleDebug
./gradlew :app:assembleDebug -Psmara.server=http://10.0.2.2:8099     # a server on this computer, from the emulator
```

## Release for testers (outside the Play Store)

```
./gradlew :app:testDebugUnitTest :app:assembleRelease
powershell -File ..\..\scripts\publish-android.ps1 -Notes "What changed, one line"
```

The release is signed with Smara's own key, kept outside the repository (`~/smara-secrets/android/signing.properties` and the
key file next to it, or `-Psmara.signing=<path>`). Without it a release build stays unsigned. Keep a copy of that key somewhere
safe: phones that installed the app can only update to an APK signed with the same key. Never publish a build signed with
Android's debug key: everyone has it, so anyone could make an "update" that installs over the app.

The publish script refuses any other key or a debuggable build, then puts the APK on the server; `/smara/android` is the
download page, `/smara/android/smara.apk` always the current file. Raise `versionCode` for every release: when the app opens
it asks `/smara/android/latest`, and if a higher one is out it shows "A new version of Smara is out" in the chat and in Settings.

## Notifications

Without Firebase the app looks for news by itself; Android allows that about every 15 minutes. For instant ones, create a Firebase
project with the Android app `com.syntarus.smara`, build with `smara.fcm.project`, `smara.fcm.appId`, `smara.fcm.apiKey` and
`smara.fcm.sender` (Gradle properties, not in the repository), and give the server `FCM_SERVICE_ACCOUNT`. A push says only
"something is new": no words of the chat go through Google.

## Not in the app yet

Widgets, controlling other apps, and signing up without WhatsApp or Telegram.
