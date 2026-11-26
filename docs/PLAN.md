# Build plan

Seven working days to a demo that can be filmed. Each phase ends with something that runs and a check that proves it. Run phases in order; each phase has a ready prompt for Claude Code.

| Phase | Days | Result | Done when |
|---|---|---|---|
| 0 Setup | 0.5 | Repo, tooling, CI, synthetic data | `make test` green in CI |
| 1 SOP copilot | 1.5 | Multilingual cited answers, eval set | ≥ 95% clause accuracy, 0 false answers on 50+ questions |
| 2 Incidents | 1.5 | Voice/photo → draft → confirm → stats | E2E: report sent in < 2 min; stats answer in Thunderbolt |
| 3 Web app + console | 1.5 | PWA (Ask, Report, My reports) + console | Playwright suite green; Lighthouse accessibility ≥ 95 |
| 4 Regulation watch | 0.5 | Fixture changes → impacted clauses → review tasks | ≥ 8 of 10 fixtures map to the right clause |
| 5 Offline, polish, video | 1 | Local model mode, audit verify, demo script | Full demo runs with network off (except video upload) |

---

## Phase 0 — setup

Tasks
- Monorepo layout from ARCHITECTURE.md §8. Python 3.12+ with `uv`; Node 24 with npm.
- `Makefile`: `make dev`, `make test`, `make eval`, `make up` (docker compose).
- `data/synthetic/`: move SOP fixtures here; generate 200 synthetic incidents with a script (seeded, reproducible). Every synthetic file starts with "DEMO - synthetic content".
- GitHub Actions: lint, tests, eval.

Prompt
```
Read ARCHITECTURE.md and CLAUDE.md. Do phase 0 from docs/PLAN.md.
Move services/mcp-sop/docs to data/synthetic/sop and update the server to read SOP_DOCS_DIR.
Add a seeded generator for 200 synthetic incidents using the taxonomy in ARCHITECTURE.md §3.2.
Add Makefile targets and a GitHub Actions workflow. Keep test_client passing.
```

## Phase 1 — SOP copilot

Tasks
- Hybrid retrieval: BM25 + local multilingual embeddings, reciprocal rank fusion.
- `answer_question` tool with citation and number verifier (ARCHITECTURE.md §3.1).
- `services/gateway`: any-llm wrapper, tier router, audit writer with hash chain.
- Ingestion for Markdown, PDF and DOCX with numbered headings.
- `eval/sop_questions.yaml`: 50+ questions in at least 5 languages, 10 of them "not covered".
- `make eval` prints accuracy, false-answer count, latency p50/p95.

Prompt
```
Do phase 1 from docs/PLAN.md. Build services/gateway first (any-llm, tiers, hash-chained audit),
then add hybrid retrieval and answer_question to mcp-sop. Write the eval set and make eval.
Do not lower the threshold to pass the eval; fix retrieval instead. Report the numbers.
```

## Phase 2 — incidents

Tasks
- `services/mcp-incidents` with the tools in ARCHITECTURE.md §3.2. SQLite in demo, Postgres-ready.
- `taxonomy.yaml`, mandatory-category flag, 72-hour deadline logic.
- Tier 2 routing enforced: test that a tier 2 call to a cloud provider raises.
- Reporter identity table separated; de-identification in read tools.

Prompt
```
Do phase 2 from docs/PLAN.md. Build mcp-incidents with the tool list in ARCHITECTURE.md §3.2.
Every AI-filled field must be stored with ai_value and human_value. Add tests proving tier 2 never
reaches a cloud model and that read tools never return reporter identity without safety_manager role.
```

## Phase 3 — web app and console

Tasks
- `apps/web`: Next.js App Router, Tailwind, zod, Playwright. Follow ARCHITECTURE.md §7 exactly (tokens, screens, tap targets).
- Server-side MCP proxy route; OIDC login with seeded demo users per role.
- PWA: Ask, Report (Web Speech API or local Whisper-class transcription; text fallback), My reports, offline queue.
- Console: Overview, Reports, SOP gaps, Audit (with chain verify), Settings (tier matrix read-only in demo).
- i18n for the 9 demo languages; RTL check for Arabic.

Prompt
```
Do phase 3 from docs/PLAN.md. Read the relevant guide in node_modules/next/dist/docs/ before writing
Next.js code, because the installed version may differ from what you know. Implement the design in
ARCHITECTURE.md §7: tokens, dark theme default at night, 56 px targets, AI markers, citation chips.
Write Playwright tests for: ask with citation, ask not covered, report end to end, audit verify.
```

## Phase 4 — regulation watch

Prompt
```
Do phase 4 from docs/PLAN.md. Build mcp-regwatch with 10 fixture regulation changes in
data/synthetic/regwatch, each with the expected affected clause. Show accuracy in make eval.
Add the console page.
```

## Phase 5 — offline, polish, video

Tasks
- Ollama or llamafile profile in docker compose; one switch in Settings to "local only".
- Thunderbolt in docker compose, preconfigured with the three MCP servers and the `sop-answer` skill.
- `docs/DEMO_SCRIPT.md` and `docs/GOVERNANCE.md`.
- Landing page (one screen): problem, 3 features, video, "built on open standards: MCP, works with Thunderbolt".

Demo script outline (3 minutes)
1. 0:00–0:20 Problem: procedures are long, reports are slow, patterns are invisible, data must stay home.
2. 0:20–1:00 Ramp worker asks in Spanish about jet blast distance → answer with citation → asks about wifi → "not covered", logged as a gap.
3. 1:00–1:50 Same worker reports a near miss by voice → draft with AI markers → edits one field → sends.
4. 1:50–2:30 Supervisor in Thunderbolt: "What keeps happening at stands 50–55?" → counts, examples, linked SOP clauses.
5. 2:30–2:50 Audit page: every AI action, model, sources, approver; chain verified. Switch to local-only model.
6. 2:50–3:00 Scale: the same servers run in every A4I airport; phase 2 shares de-identified lessons across the network.

---

## Progress

- 2026-11-26 Phase 0 done. Phase 1: gateway, verifier, coverage gate and eval in place; 36 tests green.
  Eval (BM25 only): 42/45 = 93.3%, 12/12 refusals, 8 multilingual skipped. Not run here: real embeddings
  and real model calls (no model downloads or API keys in that environment). Next: run `make eval` with
  `CLEARWAY_EMBED_MODEL=intfloat/multilingual-e5-small`, then start phase 2.
