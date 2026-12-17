# PMI Transcribe — volunteer runbook (one page)

Everything during the event is done **from phones**: recording (any phone), pairing, schedule and consent, review and
Approve. Only the one-time hub setup (section A) needs a computer.

**Look first (no install):** open the interactive preview (`make preview` writes `.demo/preview.html`, one file
that opens in any browser and can be shared as a link). Nothing is saved there and the recorder only pretends.

**Try it for real (5 minutes, any computer):** `make setup LITE=1`, then `make demo` (Windows without make: `cd hub`,
`uv run pmi-transcribe demo`) → open the address it prints: **no sign-in** in the demo. It has sample talks in every state (to review, published, failed, …) and works
without models or Google: good for training volunteers. Recordings made from a phone in the demo get the sample
talk's words. `make demo RESET=1` starts over.

## A. Set up the hub once (≈1 hour, one person)

1. **Computer — any:** Mac (Apple Silicon is fastest; Intel Macs work without speaker separation), Windows or Linux PC, with or without a graphics card. 16 GB RAM
   or more. Slower machines work too: talks are then processed in the evening instead of within 30 minutes
   (`make doctor` tells you the speed class). Keep it plugged in and stop it from sleeping.
2. **Install:** Mac `brew install ffmpeg uv git`; Ubuntu `sudo apt install ffmpeg git` + uv from astral.sh; Windows
   `winget install Gyan.FFmpeg astral-sh.uv Git.Git`. Then `git clone <repo>`, `cd pmi-transcribe`, `make setup`
   (Windows without make: `cd hub`, `uv sync --python 3.12 --extra diarize`, copy `.env.example` to `.env`).
   Never share or commit `.env`.
3. **Ollama (summaries):** install from ollama.com, then `ollama pull qwen3:14b` (`make doctor` suggests a size for your
   RAM: `qwen3:8b` for 16 GB, `qwen3:30b` for 48 GB+); put it in `.env` as `OLLAMA_MODEL`.
4. **Speaker separation (pyannote):** at huggingface.co open `pyannote/speaker-diarization-community-1`, accept the
   conditions, create a *read* token, put it in `.env` as `HF_TOKEN`. Free.
5. **Google Drive:** follow `scripts/setup_google.md` (service account + Shared Drive, ≈20 min); `make google-e2e` must
   print `GOOGLE E2E OK`; set `STORAGE_BACKEND=google_drive` and `GOOGLE_SIGNIN_CLIENT_ID`.
6. **First admin:** your Google email in `.env` as `HUB_ADMIN_EMAILS`. Everyone else is added later from a phone
   (Admin → People).
7. **An https address phones can open from anywhere (free):** install Tailscale on the hub, sign in, then run
   `tailscale funnel --bg 8000`. It prints `https://<hub>.<tailnet>.ts.net` — put it in `.env` as `HUB_BASE_URL` and as an
   authorized origin of the Google Sign-In client. **Phones need nothing installed**: venue Wi-Fi or mobile data both work.
   (Phone browsers allow the microphone only on https.)
8. `make doctor` → all OK. `make dev` (Windows: `cd hub`, `uv run pmi-transcribe serve`) → open the address on your phone,
   sign in, and check **Admin → Hub health**: everything green (it explains how to fix anything that isn't).

## B. Before the event (from a phone, the week before)

- [ ] Signed consent forms collected (`docs/CONSENT_TEMPLATE.md`).
- [ ] **Admin → Schedule and consent → + Add a talk:** title, speakers "Name (Company)", room, time, and tick the
      4 consent boxes exactly as on the signed form, with a note where the form is. Rooms: Admin → Rooms and phones →
      *Add or rename a room*.
- [ ] **Admin → People:** add editors and other admins (their Google emails). Send them the hub's address: everyone uses
      the same link at the same time, each with their own sign-in. Tip: open it once and *Add to Home Screen*
      (iPhone: Share → Add to Home Screen; Android: ⋮ → Install app): it then opens like an app.
- [ ] **Pair one phone per room:** Admin → Rooms and phones → *Pair a phone* → *Share link to the phone* → send it to
      the room's phone (message, email) → open it there. Your screen shows **✓ Paired** within seconds. Android phones
      can scan the QR code with the PMI Recorder app instead.
- [ ] On each room phone, "Add to Home Screen" the recorder page (or install the Android app); 2-minute test recording
      per room appears on the board and gets a Private doc.
- [ ] Glossary: on any session page, *Fix a term* with "add to glossary" for product names and acronyms.

## C. Event day checklist (room volunteer)

1. Phone on power, **Do Not Disturb** on. iPhone: Settings → Display → Auto-Lock → *Never*. Android app: battery setting
   *Unrestricted*.
2. Sound: phone close to the speaker, or the mixer's record out → USB-C audio adapter → phone. Speak: the level bar moves.
3. Pick the talk (preselected by time), **Start** when the speaker starts, **Stop** at the end (questions included).
4. **Browser recorder: keep the page on screen** (don't press the side button, don't switch apps). The page keeps
   the screen on by itself while recording and says so under the clock; if it says the phone may lock, set Auto-Lock
   to Never. *Stop* asks first (*Keep recording* / *Stop and upload*), and the Back gesture doesn't leave the page. If it got interrupted, open the page
   again and tap **Continue recording** — the parts are joined into one talk. The Android app may be locked.
5. Wi-Fi drops are fine: "waiting" goes up, then back to 0. Don't clear the browser data or uninstall the app while
   anything is waiting.
6. Recorder didn't work? Record with the phone's own voice recorder (iPhone Voice Memos, Android Recorder), then on
   the recorder page: pick the talk → **Upload a recording file**.

**Hub volunteer (phone):** keep **Home** open: each room shows *Recording* (red), the sound level, battery and
anything waiting to upload. "silent?" or "seen … ago" growing → call the room.

## D. After a talk (editor, on a phone, ≈10 min per talk)

**Home → Ready for review** (the Talks tab shows how many wait). Open the talk and follow its checklist:

1. **Who is speaking** — tap *Play* to hear each voice, pick the name (or *Someone else…*), *Save speakers*.
2. **Summary** — read the AI draft, fix it, *Save summary*.
3. **Quotes** — *Approve* or *Reject* each; only word-for-word quotes can be approved.
4. **Audience questions** — rewrite each without names, *Save*.

Misheard word? Transcript → *Fix a misheard word*. Then **Approve and publish**: the document goes to `Approved`
(only if the speaker agreed to publishing; otherwise the talk says *Private only*). A speaker asks to remove it →
*Remove from Approved*.

## E. When something goes wrong

| Symptom | Do this |
|---|---|
| Anything on the hub | **Admin → Hub health** lists what is wrong and how to fix it. |
| Talk says *Needs attention* | Open it, read the reason, press **Try again** (steps are safe to repeat). |
| `FAILED_SUMMARIZE` | On the hub: `ollama serve` running? `ollama list` shows the model? Retry. |
| No speakers separated | `HF_TOKEN` set and terms accepted? Transcript is still produced (one speaker). |
| "Microphone blocked" on the phone | The page must be the https Funnel address; allow the microphone in the browser settings. |
| Phone "unpaired, pair again" | Admin → Rooms and phones → Pair a phone. Recorded audio stays on the phone and uploads after pairing. |
| Talk missing or consent wrong | Admin → Schedule and consent → edit. Already-recorded talks follow the change. |
| Recording *Without a talk* | Open it → *Which talk is this?* → pick the talk (admin). |
| Drive errors | `make google-e2e`; the service account must be *Content manager* on the Shared Drive. |
| Lost hub disk | Docs and the Opus audio archive are in Drive `Private`; re-install the hub (section A). |

Data rules: raw audio is deleted from the hub after 60 days (runs daily); nothing is published without the speaker's
consent; the audit log is append-only (`pmi-transcribe audit-verify`).
