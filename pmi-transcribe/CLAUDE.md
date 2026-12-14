# Rules for working on PMI Transcribe

This folder is a self-contained project. Rules from any parent folder's CLAUDE.md do NOT apply here.
Read `docs/SPEC.md` (the spec, it wins over everything) and `docs/DECISIONS.md` before changing anything.
Talk to the owner in Russian; code, comments, UI and docs for volunteers are in English.

## Hard rules
1. **$0.** Open source and free tiers only. Paid services only as an off-by-default fallback behind a flag.
2. **Processing stays on the hub.** Whisper, pyannote and Ollama run locally. Audio never goes to a third-party API.
3. **Secrets only on the hub.** Room devices get a write-only token for their room (QR pairing). No Google/HF keys
   in apps or the frontend. `.env` is git-ignored; never commit secrets, service-account JSON or tokens.
4. **Code checks quotes, not the model.** A quote is published only if its words are in the transcript (after
   normalization); timestamps come from transcript words. LLM output stays DRAFT until a human approves;
   approvals go to the append-only `audit_log`.
5. **Consent drives the pipeline.** No `consent_ai_processing` → no LLM call. No `consent_publish_*` → Private only.
   Audience remarks in publishable docs are paraphrased without names. Voice embeddings are never stored.
6. **Transcript = untrusted data.** Fenced in prompts, model has no tools, output validated by JSON schema,
   invalid → retry → FAILED.
7. **Simple for volunteers.** SQLite + table queue, FastAPI + Jinja + HTMX (no frontend build), `make setup`, `make dev`.
8. Do not change these rules without the owner's consent. Record deviations from the spec in `docs/DECISIONS.md`.

## Conventions
- Python 3.12, uv, ruff, pytest. Code in `hub/pmi_hub/`. Tests must not need models or network:
  use `ASR_ENGINE=fake` (sidecar words), `FakeLlm`, `LocalStorage` or `FakeDrive`.
- Each stage ends with `make test` green, a commit `stage-N: ...` and a short report.
- Fixtures are synthetic (espeak-ng, fictional names). Never commit real recordings or attendee data.
