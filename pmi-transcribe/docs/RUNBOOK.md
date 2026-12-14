# PMI Transcribe — volunteer runbook (one page)

## A. Set up the hub once (≈1 hour, one person)

1. **Computer:** a Mac with Apple Silicon (16 GB+, 32 GB recommended) or a PC with an NVIDIA GPU. Keep it plugged in,
   sleep off (macOS: System Settings → Energy → "Prevent automatic sleeping").
2. **Install:** `brew install ffmpeg uv git` (Ubuntu: `sudo apt install ffmpeg git`, then uv from astral.sh).
   `git clone <repo> && cd pmi-transcribe && make setup`. This creates `.env`. Never share or commit `.env`.
3. **Ollama (summaries):** install from ollama.com, then `ollama pull qwen3:14b`. `make doctor` suggests a size for your
   RAM (`qwen3:8b` for 16 GB, `qwen3:30b` for 48 GB+); put it in `.env` as `OLLAMA_MODEL`.
4. **Speaker separation (pyannote):** log in at huggingface.co, open `pyannote/speaker-diarization-community-1`, accept the
   conditions, create a *read* token (Settings → Access Tokens), put it in `.env` as `HF_TOKEN`. Free.
5. **Google Drive:** follow `scripts/setup_google.md` (service account + Shared Drive; ≈20 min). Then
   `make google-e2e` must print `GOOGLE E2E OK`. Set `STORAGE_BACKEND=google_drive`.
6. **People:** in `.env` set `HUB_ADMIN_EMAILS` and `HUB_EDITOR_EMAILS`, and `GOOGLE_SIGNIN_CLIENT_ID`.
7. **HTTPS for laptops and remote rooms:** install Tailscale (free) on the hub and run `tailscale serve --bg 8000`.
   Use the `https://<hub>.<tailnet>.ts.net` address as `HUB_BASE_URL`. Phones/laptops in rooms install Tailscale too
   (or, on the venue LAN, the Android app also works with `http://<hub-ip>:8000`; the browser recorder needs HTTPS).
8. `make doctor` → everything OK. `make dev` → open the hub, sign in with Google.

## B. Before the event (the week before)

- [ ] Signed consent forms collected (`docs/CONSENT_TEMPLATE.md`); flags entered in `config/schedule.csv`.
- [ ] `config/event.yaml`, `rooms.yaml`, `schedule.csv` filled in; speaker names as "Name (Company)".
- [ ] Glossary: add speakers' product names and acronyms to `config/glossary.yaml`. Admin → *Reload config*.
- [ ] Each room's phone/laptop paired: Admin → *Pair a device* → room → scan QR (app) or open the link (laptop).
- [ ] Test recording of 2 minutes per room; it appears on the board and gets a Private doc.

## C. Event day checklist (room volunteer)

1. Phone on power, **Do Not Disturb** on, battery setting for PMI Recorder = *Unrestricted*.
2. USB cable from the mixer's record/aux out → USB audio interface → phone. Speak: the level bar moves.
3. Pick the talk (preselected by time), **Start** when the speaker starts, **Stop** at the end (questions included).
4. Wi-Fi drops are fine: the counter "waiting on phone" goes up and then back to 0. Don't uninstall or clear the app
   while it shows waiting chunks.
5. No phone? Record with anything, then drop the file into Drive `Inbox/<Room>` named `YYYY-MM-DD_HHMM_<room>.m4a`.

**Hub volunteer:** watch the board (each room: recording / level / last chunk / queue). Red "no heartbeat" → call the room.

## D. After a talk (editor, ≈10 min per talk)

Open the session: fix speaker names → approve/reject quotes (only "verified" quotes can be approved) → fix terms →
paraphrase audience questions (no names) → **Approve**. The Doc moves to `Approved` (only if the speaker agreed to
publishing; otherwise it stays in `Private`). A speaker asks to remove it → **Unpublish**.

## E. When something goes wrong

| Symptom | Do this |
|---|---|
| Session `FAILED_<STEP>` | Open it, read the error, press **Retry** (steps are safe to repeat). |
| `FAILED_SUMMARIZE` | `ollama serve` running? `ollama list` shows the model? Retry. |
| No speakers separated | `HF_TOKEN` set and terms accepted? Transcript is still produced (one speaker). |
| Phone "revoked/pair again" | Admin → Pair a device again. Recorded audio is kept and uploads after pairing. |
| Drive errors | `make google-e2e`; the service account must be *Content manager* on the Shared Drive. |
| Lost hub disk | Docs and the Opus audio archive are in Drive `Private`; re-install the hub (section A). |

Data rules: raw audio is deleted after 60 days (`make retention` runs daily); nobody exports transcripts of talks without
publishing consent; audit log is append-only (`pmi-transcribe audit-verify`).
