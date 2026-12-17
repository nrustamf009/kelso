# PMI Transcribe

Record talks and meetings in several rooms at once, transcribe them **locally** on one hub computer, and publish
reviewed summaries, verified quotes and transcripts to the chapter's Google Drive.

- **$0** for software and APIs: Whisper (large-v3-turbo), pyannote community-1 and Ollama run on the hub.
- **Audio never goes to a third-party API.** Room devices only hold a write-only token for their room.
- **Quotes are checked by code**, word-for-word against the transcript; AI output stays a draft until an editor approves.
- **Consent drives the pipeline**: no AI consent → no LLM; no publishing consent → Private only.

```
room phones ────chunks──▶       hub (FastAPI + SQLite queue)
Drive Inbox/<Room> ──files──▶   normalize → Whisper → pyannote → merge → Ollama summary → quote check
                                   └──▶ Google Docs: Private / Review → editor Approves → Approved  (+ Index sheet)
```

**Everything is done from phones**: any phone records in the browser (iPhone too; the Android app also records with
the screen locked), and editors and admins pair room phones, edit the schedule and consent, review and approve on
their phones. Only the one-time hub install needs a computer; Tailscale Funnel gives the hub an HTTPS address that
phones can open from anywhere.

<p>
<img src="docs/screenshots/home.png" width="190" alt="Home: what needs you, rooms live">
<img src="docs/screenshots/review.png" width="190" alt="A talk ready for review, with its checklist">
<img src="docs/screenshots/recorder.png" width="190" alt="The phone recorder">
<img src="docs/screenshots/pair.png" width="190" alt="Pairing a room phone">
</p>
<p><img src="docs/screenshots/desktop-review.png" width="780" alt="Reviewing a talk on a laptop"></p>

**One link for everyone.** Editors and admins open the same hub address at the same time from any phone or laptop, each
signed in with their own Google account; room phones each get their own pairing link. *Add to Home Screen* installs the
hub and the recorder as apps (no app store, $0). Tested with 12 people working at once.

**Look without installing anything:** `make preview` builds a one-file interactive preview of the hub with sample
data (every screen, a simulated room phone); open it in any browser or share it as a link.

## Quick start

```bash
make setup        # once: Python deps (uv), .env from .env.example, `doctor` report
make demo         # try it: sample talks in every state, no sign-in (no models, no Google)
make smoke        # whole pipeline on the bundled synthetic talk (fake ASR/LLM, dry-run Drive)
make dev          # hub on http://localhost:8000 (board, sessions, editor, admin, phone recorder)
make test         # 80 tests, no models or network needed
make e2e          # browser: whole product on two phones, 12 people at once, phone recorder, Android uploader (Playwright)
make recorder-test  # Android app: unit tests + typecheck
```

Real ASR/LLM need the steps in [docs/RUNBOOK.md](docs/RUNBOOK.md) section A (Ollama model, Hugging Face token for
pyannote, Google Drive). Then `make doctor` and `make bench FILES="talk1.m4a talk2.m4a"`.

## What's where

| Path | What |
|---|---|
| `hub/pmi_hub/` | The hub: `pipeline/` (audio, VAD, ASR, diarization, merge, glossary, exports), `llm/`, `verify/` (quote checker), `storage/` (local, Google Drive, dry-run), `jobs/` (queue, workers, retention), `inbox/`, `api/` + `web/` (FastAPI, Jinja, HTMX) |
| `hub/tests/` | pytest: one file per stage, plus e2e and `real_asr` (run on the hub) |
| `recorder/` | Android app (Expo SDK 58): see [recorder/README.md](recorder/README.md) |
| `config/` | `event.yaml`, `rooms.yaml`, `schedule.csv` (with consent flags), `glossary.yaml` — DEMO content |
| `scripts/` | `bench_asr.py` (RTF, WER, term accuracy), `google_e2e.py`, `setup_google.md`, `smoke.sh` |
| `docs/` | [SPEC](docs/SPEC.md), [RUNBOOK](docs/RUNBOOK.md), [DECISIONS](docs/DECISIONS.md), [CONSENT_TEMPLATE](docs/CONSENT_TEMPLATE.md), [PILOT_PLAN](docs/PILOT_PLAN.md) |

## Status

Stages 0–11 (8: phones-only operation, 9: interface and whole-product test, 10: minimal design, many people, install as an app, 11: no-sign-in demo and preview, recorder that keeps going, stack checks) are implemented and tested with synthetic data. Not yet done on real hardware: Whisper/pyannote/
Ollama runs and the ASR benchmark on the chapter's recordings, the Google Workspace setup, and the 6-hour test on an
Android phone and a recording test in iPhone Safari — see [docs/PILOT_PLAN.md](docs/PILOT_PLAN.md) and the open points marked **owner** in
[docs/DECISIONS.md](docs/DECISIONS.md).

Licences: code is the chapter's; pyannote community-1 is CC-BY-4.0 (attribution is printed in every document);
htmx is 0BSD. Config and fixtures are fictional demo content.
