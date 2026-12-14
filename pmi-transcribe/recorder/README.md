# PMI Recorder (Android)

Records one room's talks from the mixer (USB audio interface) or the phone's microphone and uploads them to the hub.
Free to build and install (no Play Store needed). iPhone is not supported yet (see `docs/DECISIONS.md`).

## How it records without losing audio

- One continuous **AAC-ADTS file per talk** (48 kHz mono, 64 kbit/s), written by Android's MediaRecorder inside a
  foreground service (the "recording" notification). There is no stop/start between chunks, so there are no gaps.
- The upload queue (`src/core/uploader.ts`) cuts the growing file into ~60 s byte ranges (480 kB) and uploads each
  with its SHA-256. The hub joins them back byte-for-byte. Chunks stay on the phone until the hub confirms them;
  the file is deleted only after the hub confirms the whole recording.
- Queue state is in SQLite: after a crash or reboot the app reopens, closes the interrupted recording at its last
  byte and uploads it. Offline? Chunks wait and upload when Wi-Fi is back (retry 2 s → 60 s).
- With the screen locked, Android pauses JavaScript timers. The app keeps working from the live level stream
  (a second, lightweight 16 kHz capture used for the level meter), which wakes the uploader every 5 s.

## Install on a phone (once per phone)

You need: a computer with **Node 22.18+**, **JDK 17** and the **Android SDK** (install Android Studio, free).

```bash
make recorder-install        # npm ci
make recorder-android        # expo prebuild + gradle assembleRelease
# APK: recorder/android/app/build/outputs/apk/release/app-release.apk
```

Copy the APK to the phone and open it (allow "install unknown apps"), or with the phone on USB (developer mode):
`cd recorder && npx expo run:android --variant release`.

The release APK is signed with the template's debug key: fine for a chapter's own phones. For the Play Store,
create a real keystore (see Android docs) — not needed for the pilot.

Alternative: `npx eas-cli build -p android --profile apk --local` (needs a free Expo account).

## Using it

1. Hub: **Admin → Pair a device → Room X** shows a QR code. In the app tap **Scan QR code**.
2. Plug the mixer's USB audio interface into the phone (USB-C OTG). Android uses it automatically; the level bar
   must move when someone speaks. No USB? The phone's mic works, placed near the speaker.
3. Pick the talk (the current one is preselected) and tap **Start recording**. Tap **Stop** at the end.
4. Keep the phone on power. Settings → Apps → PMI Recorder → Battery → **Unrestricted** (otherwise some phones
   stop the upload in the background). Turn on Do Not Disturb so calls don't interrupt the recording.

## Development

```bash
make recorder-test           # unit tests (Node, no phone) + TypeScript typecheck
make e2e                     # (in hub/) includes the app's uploader against a real hub
npx expo start               # dev server; the app needs a development build (not Expo Go)
```

`src/core/` is plain TypeScript without React Native imports, so it runs in Node tests. `src/native/` binds it to
expo-sqlite, expo-file-system, expo/fetch and expo-secure-store. Expo SDK 58; versions follow
`npx expo install --check`.
