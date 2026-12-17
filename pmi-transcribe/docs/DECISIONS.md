# Decisions and deviations from the spec

Newest first within each section. "SPEC" = `docs/SPEC.md`. Anything marked **owner** needs the chapter's confirmation.

## 1. Defaults chosen without the owner (the 5 open questions) — **owner: confirm or change**

| Question | Default | Where it lives | To change |
|---|---|---|---|
| Hub hardware | Mac Apple Silicon, 32 GB; autodetected (`hardware.py`) → MLX Whisper on Mac, faster-whisper on CUDA/CPU; Ollama model by RAM | `ASR_ENGINE=auto`, `OLLAMA_MODEL` | `.env` |
| Google account | Google Workspace for Nonprofits + **Shared Drive** + service account. OAuth with a normal account is the fallback (`GOOGLE_AUTH_MODE=oauth`) | `scripts/setup_google.md` | `.env` |
| Recording devices | **Phones only** (owner, 2026-12-15): any phone in the browser (`/recorder`, iPhone included), the Android app for screen-off recording, and file upload from the phone for anything recorded with another app; no laptops, no iPhone app | `recorder/`, `/recorder` | — |
| Remote rooms / network | **Tailscale Funnel** on the hub gives a public HTTPS address; phones install nothing. Plain LAN also works for the Android app | RUNBOOK A7 | — |
| WordPress | Not integrated: Google Docs only. Approved docs can be pasted into WordPress by hand | — | new stage |

## 2. Architecture

- **Package name `pmi_hub`** instead of SPEC's `app/`: avoids a clash with the many `app` modules in dependencies and
  with `app()` (the FastAPI factory). Layout otherwise follows SPEC §8.
- **Workers are threads inside the web process** (one per lane: io, asr, llm; plus Inbox watcher and daily retention).
  One `make dev` runs everything; jobs survive restarts (`recover_stale`). SQLite in WAL mode.
- **VAD:** Silero VAD v6 via the ONNX copy bundled with faster-whisper (`faster_whisper.vad`) — no torch needed for VAD.
  VAD cuts silence before Whisper and timestamps are mapped back to the original timeline.
- **Repetition loops** (a known Whisper failure on silence/music) are dropped after ASR (`drop_repetition_loops`).
- **Inbox watcher polls `files.list`** on the `Inbox/<Room>` folders every 45 s instead of the Drive Changes API. Same
  latency for our use, no page-token state to lose, works with service accounts on Shared Drives. Dedup by md5/sha256.
- **Drive scope:** full `drive` + `spreadsheets`. `drive.file` cannot see files that people drop into the Inbox by hand.
  The service account only has access to the chapter's Shared Drive, which limits the blast radius.
- **Google Docs are created by uploading HTML** with `mimeType=application/vnd.google-apps.document` (one call, keeps
  headings/links) instead of batchUpdate requests. The Index is a Google Sheet (`Index.csv` in local mode).
- **Opus archive goes to Drive `Private`** (SPEC §3: ~14 MB/h fits the free 15 GB) so audio survives the 60-day
  retention on the hub. Sessions without recording consent (`ARCHIVED_ONLY`) keep their archive on the hub only and
  lose it after 60 days. **owner:** confirm this reading of "archive only".
- **Audit log:** append-only by SQLite triggers (UPDATE/DELETE abort) **plus** a SHA-256 hash chain
  (`pmi-transcribe audit-verify`), so tampering with the file itself is detectable.
- **Auth:** Google Sign-In (Google Identity Services, redirect mode) with email allowlists for admin/editor; a break-glass
  local admin password (`HUB_ADMIN_PASSWORD`, optional). Devices get per-room write-only bearer tokens (sha256-hashed in
  the DB), pairing codes are single-use and expire after 10 minutes.
- **Paid fallback:** the flag `PAID_FALLBACK_ENABLED` exists and defaults to `false`; **no paid provider is implemented**.
  Adding one requires the owner's consent (hard rule 1) and must not receive audio without consent_ai_processing.

## 3. Quotes, LLM and consent

- Quote check: NFKC + lower-case + punctuation-insensitive tokens; **exact contiguous match → verified**; a close
  match (≥95% token similarity, ±2 words) → `needs_review`, never auto-published; audience or cross-speaker quotes are
  rejected. The published text and timestamps are always taken from the transcript words, not from the model.
- LLM: Ollama `/api/chat` with `format=<JSON schema>`, `think:false` (retried without it if the model rejects it),
  `num_ctx` 32768, temperature 0.2; transcript fenced with a random delimiter, forged delimiters neutralized; strict
  Pydantic validation (`extra=forbid`) → one retry with the error → `FAILED_SUMMARIZE`. ≤75 min in one pass, longer in
  15-minute blocks then reduce.
- **Model tags not verified here** (no network to ollama.com in the build environment): defaults are `qwen3:14b`
  (32 GB), `qwen3:8b` (16 GB), `qwen3:30b` (48 GB+). SPEC also mentions "Gemma 4 26B MoE": its Ollama tag was not
  known at build time — check `ollama.com/library` and put the tag in `OLLAMA_MODEL`. Decide in the pilot.
- Consent semantics in code: no recording consent → Opus archive only, status `ARCHIVED_ONLY` (or recording blocked if
  `event.yaml: no_recording_consent: block`); no AI consent → ASR only, `llm.skipped` in the audit log; no publish
  consent → Private only and Approve is refused. **Unscheduled recordings get all consents = no** until an admin
  assigns them to a talk (consent changes need a note and are audited).
- Audience remarks in publishable docs: paraphrase written by the editor (the LLM suggests one); without it the doc says
  "[Audience question — paraphrase pending editor review]" with no text. Private doc keeps the verbatim text.
- Voice embeddings: pyannote's output (including embeddings) is discarded right after reading the speaker turns;
  nothing but turns is written to disk. Speaker names come from the schedule + the editor, never from voiceprints.

## 4. Recorders

- **Everything from a phone (owner, 2026-12-15).** Recording, pairing, schedule and consent, people, rooms, review and
  Approve all work on a 390 px screen (checked with Playwright on an emulated iPhone 13 and Pixel 7: no horizontal
  scroll, no console errors). Only the one-time hub install needs a computer. The laptop recorder is gone as a
  separate mode: the same `/recorder` page is now built for phones.
- **Phone browser recorder (any phone):** MediaRecorder time-slices (15 s; webm/opus on Android Chrome, mp4/AAC on
  iPhone Safari, 64 kbit/s), each slice stored in IndexedDB before upload, SHA-256 per chunk, resumes after reload;
  the hub byte-concatenates each recording (`kind=stream`). Installable as a home-screen app (web manifest + icons).
  IndexedDB records are updated with read-modify-write in one transaction (`patchRec`): the recorder, the uploader and
  Stop change the same record concurrently, and whole-record writes of stale copies lost `total`/`hold` (found by the
  e2e test).
- **Interruptions join into one talk (`group_id`).** Phone browsers stop the microphone when the screen locks, a call
  comes in or the app is switched. The page closes that part, keeps the talk open (recordings are "held": not
  finalized), and starts a new part in the same group when the page is visible again (automatically, or with
  **Continue recording** after a reload). The hub puts recordings with the same device + `group_id` in one session and
  joins them in start order at assembly (each part decoded to PCM, then concatenated). The gap while the phone was
  locked is lost; the Android app has no such gap.
- **iPhone limits (no paid Apple account, rule 1):** Safari cannot record with the screen off. Mitigations: Wake Lock
  (keeps the screen on while the page is open), Auto-Lock → Never for the event, Continue recording, and the fallback
  "record with Voice Memos, then **Upload a recording file**" (any audio/video file; sliced into 4 MB parts in
  IndexedDB, resumable, own session for the chosen talk). **Not tested on a real iPhone here** (Chromium only): Safari's
  mp4 time-slice concatenation must be checked in the pilot (PILOT_PLAN).
- **Browser microphone and Google Sign-In need HTTPS** on anything but localhost. Options:
  1. **Chosen: `tailscale funnel --bg 8000`** (free): public `https://<hub>.<tailnet>.ts.net` with a real certificate;
     phones install nothing and work on venue Wi-Fi or mobile data. Trade-off: the hub is reachable from the internet.
     Every page except `/recorder`, the pairing exchange and `/login` needs a Google sign-in or a room token; pairing
     codes are single-use and expire after 10 minutes; room tokens are write-only for one room.
  2. `tailscale serve --bg 8000`: same certificate, reachable only inside the tailnet, but **every phone** must install
     Tailscale and join the tailnet — more work for volunteers, safer. Switch by running `serve` instead of `funnel`.
  3. A LAN certificate (`HUB_TLS_CERT/KEY`, e.g. `mkcert`) needs the CA installed on each phone — not practical.
- **Admin edits config files from the phone.** Schedule/consent and rooms are still the files in `config/` (so a
  volunteer can also edit them by hand), written atomically; the previous version is kept in `config/.history/`.
  Overlapping talks in a room are refused; a consent change needs a note and is audited; sessions already recorded
  for an edited talk follow the change (consent change re-runs the steps it affects). People (editors/admins) added
  from the phone live in a `person` table; `.env` admins/editors still work and can't be removed from the UI.
- **Forward-only column migration** (`_add_missing_columns`): a hub updated in place gets new nullable or defaulted
  columns (e.g. `recording.group_id`) without a migration tool.
- **Android app — one continuous AAC-ADTS file, chunked by byte ranges** (not stop/start every 60 s). Found in the
  expo-audio 58 sources: (a) JS timers stop when the screen is off (React Native pauses them), so a JS-driven 60 s
  rotation would not run in the background; (b) expo-audio stops its foreground service whenever the only recorder
  stops, and Android 12+ does not allow restarting a microphone service from the background. Rotation would therefore
  break as soon as the phone is locked, and each restart leaves a gap. Options considered:
  1. **Chosen:** one MediaRecorder per talk writing ADTS (a self-delimiting, streamable AAC format); the uploader sends
     fixed 480 kB ranges (~60 s) with SHA-256; the hub joins them byte-for-byte. Gapless, crash-safe (the file is the
     queue), no native code. Background ticks come from a second lightweight 16 kHz capture (`AudioStream`, also the
     level meter); if a phone refuses two captures, uploads continue whenever the app is in the foreground.
  2. A custom Expo native module using Android `MediaRecorder.setNextOutputFile` (gapless rotation into separate .m4a
     files). More moving parts, needs Kotlin maintenance; keep in reserve if option 1 fails the 6-hour device test.
- **USB input:** expo-audio's input list only shows built-in, wired-headset and Bluetooth mics, not USB devices.
  Android routes recording to a plugged-in USB audio interface automatically on most phones; the level meter is the
  check. If a phone doesn't, use a USB-C audio interface that presents as a headset, or option 2 above.
- **Cleartext HTTP is allowed in the Android app** (`usesCleartextTraffic`) so it works with `http://<hub-ip>:8000` on a
  venue LAN. The token is write-only for one room; HTTPS via Tailscale is still recommended.
- **No iPhone app** in v1: iOS background recording works with expo-audio, but installing needs a $99/year Apple
  developer account or 7-day free signing (SPEC §4). iPhones use the browser recorder or Voice Memos + upload (above).
  **owner:** if the chapter gets an Apple developer account, the Expo app builds for iOS with the same code.
- The Android app is built locally (`expo prebuild` + Gradle, free). Not tested on a physical phone in this environment
  (no Android SDK/device here): the TypeScript compiles, the Android bundle builds, `expo prebuild` produces the
  expected manifest (RECORD_AUDIO, FOREGROUND_SERVICE_MICROPHONE, microphone foreground service), and the app's upload
  core is tested against a real hub with a real ADTS file. **The 6-hour device test is in PILOT_PLAN.**

## 5. Interface (stage 9)

- **Plain words instead of pipeline codes.** People see *Recording, Processing (step n of 7), Ready for review,
  Private only, Published, Needs attention, Audio only*; the internal statuses (`DRAFT_IN_DOCS`, `FAILED_<STEP>`…) stay
  in the database, the API and the audit log. Mapping in `api/ui.py`.
- **Home = "what needs me".** To-do counters (to review, failed, without a talk) above live room cards (recording,
  sound level, battery, waiting uploads). The Talks tab shows how many talks wait for a person.
- **Review is a checklist, not a set of forms:** who is speaking (voices with ▶ samples) → summary → quotes →
  audience questions → Approve. The checklist is guidance only: Approve is not blocked by it (the code-level gates —
  consent, word-for-word quotes, no audience names — stay as before). It is computed from the audit log and the
  editorial file, and updates in place when a quote is decided (htmx out-of-band swap).
- **Admin split into one screen per job** (rooms and phones, schedule and consent, people, hub health, audit log).
  Pairing shows **✓ Paired** as soon as the phone uses the code (polled; htmx stops polling with HTTP 286).
- **Hub health** (`health.py`) is shared by `make doctor` and Admin → Hub health: each check has a level and a fix in
  plain words, so a volunteer can tell the person who set up the hub what to do.
- **Bottom tab bar on phones**, top bar on computers (stage 10: sidebar on wide screens); light and dark themes (`prefers-color-scheme`); 44 px tap targets;
  every field labelled (checked by the browser journey test). No build step: one CSS file, one small JS file.
- **Saved messages** come from `?done=<key>` on the redirect, mapped to fixed texts (`ui.FLASH`): nothing from the URL
  is shown, so it can't be used to inject text. Errors from forms show a page with the reason and *Go back*; the
  device API and htmx still get JSON.
- **iPhone playback:** the archive is Ogg/Opus, which older Safari can't play; the player offers an AAC copy made on
  first play (`listen.m4a`, cached, deleted with the audio by retention). Range requests work (Safari needs them).
- **`make demo`** starts a hub with DEMO talks in every state, fake ASR/LLM and local storage, for training and for
  trying the interface; data lives in `.demo/` (git-ignored). In demo mode and in browser tests, any recording gets the
  sample talk's words (`FAKE_ASR_SIDECAR`, only read by the fake engine).
- **Tested as a product:** `tests/test_stage9_journey_e2e.py` drives two emulated phones through the whole flow
  (add talk → pair → record → live board → processing → review → approve → check the published document → unpublish →
  people → hub health) against a hub with its workers running, and fails on console errors, unlabelled fields, buttons
  under 32 px or pages wider than the screen. It found and fixed a false "silent?" alarm at the start of a recording
  (the phone now reports the loudest level since its last heartbeat).

## 6. Visual design, many people, install as an app (stage 10)

- **Quiet, neutral look** (owner: "more professional, minimal, like the best AI apps; it looks cartoonish"). Black
  primary buttons, white/grey surfaces, hairline borders, one typeface; colour only for status (a small dot in a
  neutral pill) and for the red record button. No emoji anywhere in the hub: line icons drawn for the project
  (`api/icons.py`, inline SVG, `currentColor`). New monochrome logo (`static/logo.svg`, PNG icons rendered from it).
- **Inter** (SIL Open Font License, `static/fonts/`, Latin subset, 48 KB) is served by the hub itself, so every phone
  shows the same type and no font CDN is contacted. Licence file next to it.
- **Desktop: left sidebar** (Home, Talks, Admin, account at the bottom), like the chat apps people know; tablets get a
  top bar, phones keep the bottom tab bar. Same HTML, CSS only. Dark mode follows the phone.
- **One link, many people.** The hub is an ordinary web server: every editor and admin opens the same address and
  signs in with their own Google account; each room phone has its own pairing link. SQLite runs in WAL mode (many
  readers, one writer at a time, 10 s busy timeout), so parallel work is safe; when two editors change the same field,
  the later save wins and both are in the audit log. `tests/test_stage10_many_people_e2e.py` signs in 12 browsers
  at once (phones and laptops), opens every main page and decides the same quotes in parallel: no errors, p95 well
  under a second on a laptop, audit chain intact. One hub serves one chapter (one event config); another chapter runs
  its own hub.
- **"Can it be an app?" Yes, as an installable web app (PWA), at $0.** Both the hub (`/`) and the recorder
  (`/recorder`) have a manifest and icons: *Add to Home Screen* (iPhone Safari: Share → Add to Home Screen; Android
  Chrome: Install app) gives an icon and a full-screen window with no browser bar. Store apps were not built: the
  Apple developer account costs USD 99 a year and Google Play USD 25 once, which the $0 rule excludes, and a store app
  would add a release process for volunteers. The Android recorder app (stage 6) stays as an APK for side-loading.
  **Owner:** if the chapter wants store listings later, wrapping the same pages (e.g. Capacitor) is the cheapest path.

## 7. No sign-in demo, recorder that keeps going, the chapter's stack (stage 11)

- **Demo without signing in** (owner: "without registration, so people can just look"). `make demo` sets
  `HUB_OPEN_DEMO=true`: everyone who opens it is a demo admin (audited as `guest@example.org`) and a notice says
  it is sample data. **Guard:** the hub refuses to start with open access unless ASR and LLM are fake, storage is not
  Google Drive and the paid fallback is off (`Settings.check_open_demo`, checked at start-up and on every request;
  tests). A real hub always asks for Google sign-in. `make demo` with `--sign-in` keeps the password.
- **Preview without any install:** `make preview` renders every DEMO screen with the real templates into one HTML file
  (hash navigation, inline font and logo, the synthetic talk as MP3 for *Play*). Buttons answer on the page only;
  the recorder is simulated (no microphone). It can be opened from a file or shared as a link.
- **Start → nothing stops by accident.** While recording, the page keeps the screen on (Wake Lock; on phones without
  it, a 1.5 KB muted looping video, the usual fallback for older iPhones) and says which; the lock is taken again
  whenever the page comes back. *Stop* opens an in-page question (*Keep recording* / *Stop and upload*) instead of a
  system dialog; the Back gesture or button is caught (it would close an installed app); Unpair is hidden; leaving
  the page asks first (as before). If the OS still stops the microphone (side button, call), the parts are joined.
- **The chapter's stack, checked here:** dependencies resolve with ready-made wheels for Mac Apple Silicon, Windows
  x64 and Linux (`uv pip compile --only-binary :all:` per platform). PyTorch no longer ships for Intel Macs, so
  `make setup` skips speaker separation there (talks are still transcribed; voices are not split). Windows needs no
  make (commands in RUNBOOK A). iPhone Safari's fragmented MP4 and Android Chrome's WebM, cut at arbitrary byte
  offsets and interrupted mid-talk, join into one talk of the right length (`test_stage11_phone_stack.py`). Google
  Drive/Docs are exercised with the in-memory Drive (`make google-e2e DRY=1`); a real Workspace and real phones stay
  in PILOT_PLAN.

## 8. Home that says what to do, live recording in the preview (stage 12)

- **Home lists each talk that waits for a person** instead of counters. Each row says what happened and what is left
  ("Writing the summary failed: Ollama is not running on the hub"; "Check who is speaking · Read the summary ·
  Approve or reject 2 quotes"; "Recorded outside the schedule") with one button: **Try again**, **Review** or
  **Assign a talk**. Talks still processing are listed with their step ("Step 3 of 7"). Rooms stay as they were.
- **Sample content without placeholder wording.** The sample event is "Project Leadership Day 2027"; speakers have
  plain fictional names. One line says the talks and people are fictional (the open demo bar and the preview bar);
  nothing else is labelled DEMO. The fake LLM's text no longer starts with "(DEMO summary, not AI)": the hub health
  page already says "Sample mode: summaries are sample text, not AI", and the fake LLM only runs where every engine
  is a fake one (`check_open_demo`).
- **Try a recording (preview only).** The one-file preview declares the artifact `dictation` capability: where the
  viewer's browser offers it (Chrome or the Claude desktop app), Start records their voice and the words appear
  live; nothing is kept. Elsewhere it plays the bundled synthetic talk through a Web Audio analyser (a real level
  meter) and shows its real timed words and speaker turns. After Stop it runs the hub's steps on that text in the
  page: glossary fixes (the real `glossary.yaml`), the word-for-word quote check (same rule as `verify/quotes.py`),
  then the talk appears on Home and in Talks, ready for review, and Approve publishes it.
  - **Deviation, preview only:** in that page speech recognition is the browser's, not the hub's Whisper. The page
    says so. The hub itself is unchanged: audio never leaves it (rule 2).

## 9. Environment notes (build session)

- The requested new repository `pmi-transcribe` could not be created from the build session (GitHub API 403 for the
  integration). The project lives in the `pmi-transcribe/` folder of the working repository on branch
  `claude/optimistic-hopper-aiezku`, self-contained, and can be moved with history:
  `git subtree split --prefix=pmi-transcribe -b pmi-only && git push <new-repo-url> pmi-only:main`.
- Hugging Face and ollama.com were not reachable from the build session, so **real Whisper/pyannote/Ollama were not run
  here**. Tests use a fake ASR (sidecar words), a fake diarizer and a fake LLM; `make bench` and `make doctor` on the hub
  are the first real runs (`pytest -m real_asr` exists for that).
- Times: schedule times are local to `event.yaml: timezone` (America/Vancouver); stored as UTC; shown in event time.
