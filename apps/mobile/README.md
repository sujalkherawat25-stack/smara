# Smara for Android

The same Smara people chat with on WhatsApp and Telegram, in its own app: one chat, a voice mode, and a few settings for the PC.
Kotlin and Jetpack Compose, Android 8 and newer.

| Screen | What it does |
| --- | --- |
| Sign in | Opens WhatsApp or Telegram with the code written; a tap on Yes there signs this phone in. |
| Chat | One conversation across every channel, approval buttons, files Smara sent, "Report this answer". |
| Voice | Tap and talk; Smara answers aloud and listens again. Yes or No is always a tap, never a guess from sound. |
| Settings | The PC (online, current work, stop, connect, disconnect), voice language, notifications, sign out, delete account. |

The server half is `server/src/phone` (routes under `/app/v1`). The phone's token reads and writes only its owner's chat, is kept
encrypted with a key in the Android Keystore, and is not backed up. Speech goes through `/bridge/stt` and `/bridge/tts`.

## Build

JDK 17 and Android SDK 36.

```
./gradlew :app:testDebugUnitTest :app:assembleDebug
./gradlew :app:assembleDebug -Psmara.server=http://10.0.2.2:8099     # a server on this computer, from the emulator
```

## Notifications

Without Firebase the app looks for news by itself; Android allows that about every 15 minutes. For instant ones, create a Firebase
project with the Android app `com.syntarus.smara`, build with `smara.fcm.project`, `smara.fcm.appId`, `smara.fcm.apiKey` and
`smara.fcm.sender` (Gradle properties, not in the repository), and give the server `FCM_SERVICE_ACCOUNT`. A push says only
"something is new": no words of the chat go through Google.

## Not in the app yet

Sending photos and files, widgets, controlling other apps, and signing up without WhatsApp or Telegram.
