# Build plan — v2 (simplified)

Five working days to a demo that can be filmed.

| Day | Result | Done when |
|---|---|---|
| 0 | Blockers checked | Terms sections 3–4 and 6 read; eligible = yes, or stop and keep this as a portfolio piece |
| 1 | EASA corpus | Aerodromes Easy Access Rules XML ingested into clauses with revision; fictional airport rules added |
| 2 | Multilingual retrieval | Embeddings on; eval ≥ 95% on covered questions, 0 false answers, other languages measured |
| 3 | Staff page | One mobile page: ask → answer with citation, or "not covered" |
| 4 | Thunderbolt console | Self-hosted Thunderbolt connected with token; skill `airside-rules`; supervisor questions work, including `question_stats` |
| 5 | Video and site | 3-minute video, one-page site, application text |

## Prompts for Claude Code

Day 1
```
Read ARCHITECTURE.md and CLAUDE.md. Add an ingest adapter for the EASA Easy Access Rules XML
(Aerodromes, Reg. (EU) 139/2014) in services/mcp-sop/ingest.py: one clause per article, AMC or GM
paragraph, with the EASA revision as version and a source URL. Put the file in data/public/easa/.
Write data/demo/airport-airside-rules.md as clearly fictional airport rules. Update the eval set.
```

Day 2
```
Turn on CLEARWAY_EMBED_MODEL=intfloat/multilingual-e5-small, run make eval, and fix retrieval
until covered accuracy is >= 95% with 0 false answers. Do not lower thresholds to pass.
Report numbers per language.
```

Day 3
```
Build apps/staff: one mobile page (Next.js, read node_modules/next/dist/docs first) that calls
answer_question through a server route holding SOP_TOKEN. Follow ARCHITECTURE.md "Staff page".
Playwright tests: answer with citation, not covered, dark theme, 56 px targets.
```

Day 4
```
Add infra/docker-compose.yml with mcp-sop and Thunderbolt (self-hosted). Preconfigure the
connection with the token and a skill airside-rules. Write docs/DEMO_SCRIPT.md.
```

## Demo script (3 minutes)

1. 0:00–0:20 Problem: dozens of companies work airside under one set of airport rules; staff can't find answers fast, and the airport can't see where rules are unclear.
2. 0:20–1:10 A fueller asks in Spanish about vehicle distance from aircraft → short answer, clause and revision → asks about wifi → "not covered", logged.
3. 1:10–1:50 Safety office in Thunderbolt: "What did people ask about most this week?" → top clauses; "Which questions had no answer?" → gap list.
4. 1:50–2:30 Audit: every answer with model, sources, time; chain and anchors verified. Switch to a local model, same answers.
5. 2:30–3:00 Scale: same server in every A4I airport, EU rules shared, airport rules on top. Phase 2: incident intake and de-identified lessons across the network.

---

## Progress

- 2026-11-26 Phase 0 and most of v1 phase 1 done (gateway, verifier, coverage gate, eval, CI).
- 2026-11-27 v2 scope. Added bearer-token auth, `question_stats`, external audit anchors. 39 tests green.
  Eval (synthetic corpus, BM25 only): 42/45 = 93.3%, 12/12 refusals. Next: day 0 blockers, then EASA corpus.
