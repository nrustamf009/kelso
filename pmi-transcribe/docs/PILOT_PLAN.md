# Pilot plan

Goal: run PMI Transcribe at one chapter event, measure it against the targets below, and decide the ASR/LLM models
for production. Metrics come from SPEC §9.

## Before the pilot

| When | What | Who |
|---|---|---|
| −4 weeks | Hub set up (RUNBOOK A), `make doctor` all OK, `make google-e2e` OK | Tech lead |
| −3 weeks | Consent forms sent with the speaker kit (`CONSENT_TEMPLATE.md`, reviewed by a lawyer) | Program lead |
| −2 weeks | **ASR bench on our own audio**: 3 old recordings (≥10 min each, different accents), human-corrected reference transcripts → `make bench FILES="..."` for `large-v3-turbo` and `large-v3` | Tech lead + 1 editor |
| −2 weeks | **6-hour device test**: each Android phone records 6 h from the mixer's USB with Wi-Fi switched off for 10 min every hour; then check the session on the hub | Room volunteers |
| −2 weeks | **Phone browser test**: on each iPhone and Android phone without the app, record 45 min in the browser via the Funnel address, lock the screen once and tap *Continue recording*, upload one Voice Memos file; check on the hub that the parts form one session and play without glitches (the joining of Safari's MP4 and Chrome's WebM slices is covered by `test_stage11_phone_stack.py` with synthetic files; this checks real phones) | Room volunteers |
| −1 week | Dress rehearsal: 2 rooms × 30 min, editors do the whole review flow, Approve, check Drive | Everyone |

## Metrics and targets

| Metric | Target | How to measure |
|---|---|---|
| Lost chunks | **0** | For each recording: hub `Chunk` rows = `expected_chunks`; app "waiting on phone" ends at 0; audio duration on hub vs. wall clock of the talk (±2 s). |
| End of talk → Doc in Drive | **≤ 30 min** | Audit log: `recording.finalized` (or `session.created` for Inbox files) → `doc.draft_published`, per session. |
| WER on our recordings | Report; decide model | `scripts/bench_asr.py` with reference transcripts (WER + RTF in `data/bench/results.jsonl`). Guideline: WER ≤ 12% on native speakers, ≤ 18% on accented speakers before publishing full transcripts. |
| Speaker names & PMI terms | ≥ 95% correct after glossary | Bench "term accuracy" + editor checklist: every speaker/company name and acronym in the final Doc. |
| Editor edits per talk | Report (aim ≤ 15 edits, ≤ 15 min) | Audit log: count of `speakers.mapped`, `quote.*`, `term.fixed`, `editorial.saved` per session; editors note minutes spent. |
| Verified quotes | 100% of published quotes pass the exact check | Built in (`is_publishable` gate); report rejected/needs-review rate. |
| Consent errors | 0 | Spot-check: no Doc in `Approved` for sessions without publish consent; no `llm.summarized` audit entry for a session without AI consent. |

## During the pilot

- One hub volunteer watches the board; room volunteers follow RUNBOOK C.
- Write down every incident (time, room, what happened, what was done) in a shared sheet.

## After the pilot (report, 1 week later)

1. Table of the metrics above per room and per talk.
2. Decision: ASR model (`large-v3-turbo` vs `large-v3`), LLM size, whether diarization is good enough to keep on.
3. Glossary additions; RUNBOOK fixes from the incident sheet.
4. Go / no-go for the next event; list of issues for the next iteration (e.g. an iPhone app if the browser test fails, see DECISIONS).
