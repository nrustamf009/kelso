# Architecture — v2 (simplified)

> **Name:** not chosen. "Clearway" and "Wingwalker" are taken in software classes and must not be used publicly. Code names (`clearway_gateway`) are internal and will be renamed with the final name. Never use "Thunderbird", "Thunderbolt", "Mozilla", "Copilot" or any airport or employer name in the product name, logo or domain. "Works with Thunderbolt" in docs is fine.

**One line:** a self-hosted assistant that answers airside rule questions with exact citations for every company's staff at an airport, says "not covered" when the rules don't cover something, and shows the airport what people keep asking about. Data stays inside the airport, any model can be used, every AI action is logged.

**Target:** Airports for Innovation 2nd Joint Call, Challenge 1. Areas: 1.6 Knowledge management and training (primary), 1.5 AI decision support, 1.2 Safety analytics (through question signals). Deadline 11 January 2027, 23:59 CET. The application accepts links only, so the deliverable is a working demo, a one-page site and a 3-minute video.

## What changed from v1, and why

| v1 | v2 | Why |
|---|---|---|
| SOPs of a ground handler | **Airside rules the airport owns** (airside safety rules, vehicle rules, apron procedures, winter ops), used by all companies on the apron | A4I members are airport operators; ground-handling SOPs belong to handlers. The airport owns airside rules and has to make every tenant's staff follow them |
| Incident reporting (voice, photos, 72-hour clock) | **Moved to phase 2 (vision)** | Personal data, union approval, SMS integration and ECCAIRS export turn a pilot into a months-long IT and legal project. Without it the pilot uses no personal data |
| Synthetic documents | **Public regulations**: EASA Easy Access Rules for Aerodromes (Reg. (EU) 139/2014), including the new ground-handling material under Reg. (EU) 2025/21 | Real text with real structure. EUR-Lex data may be reused for commercial and non-commercial purposes, and EASA publishes it as PDF and XML |
| Voice everywhere | **Text first**; local speech is optional later | Browser speech APIs can send audio to a cloud provider, which breaks the data-stays-home promise; jet noise needs testing first |
| Separate regulation-watch service | **Folded into document control** (versions, "what changed" between revisions) | Same documents, fewer moving parts |
| Own web console | **Thunderbolt is the console** for supervisors and the rules owner; our only UI is a small mobile page for staff | Less to build, and it gives the Thunderbolt team a real reference use |

## Principles (unchanged)

1. **No clause, no answer.** Below the coverage threshold the answer is `no_basis`, logged as a gap.
2. **Human decides.** The assistant is a reference tool, not an instruction source. Each answer shows the clause and its revision.
3. **Everything is logged** in a hash-chained audit log, with the head hash anchored outside the database.
4. **Data stays home.** Self-hosted. Default model is local. Tier 2+ data can never reach a cloud model (enforced and tested).
5. **Model-agnostic and open protocols.** One gateway (`any-llm`); every capability is an MCP server.
6. **Clean room.** No employer or airport data, code, forms or branding.

## Components

```mermaid
flowchart LR
  S[Staff of any airside company<br/>phone page] --> P[mcp-sop]
  M[Airside safety office /<br/>rules owner] --> T[Thunderbolt<br/>self-hosted]
  T --> P
  P --> G[gateway<br/>tiers, any-llm, audit]
  G --> L[local model]
  G -. tier 0-1 only .-> C[cloud model, optional]
  P --> D[(documents:<br/>EASA rules + airport rules)]
  P --> A[(audit log + anchors,<br/>gaps, question stats)]
```

### mcp-sop (exists, v0.3)

| Tool | Read-only | Purpose |
|---|---|---|
| `answer_question` | yes* | Cited answer, verified (citations retrieved, numbers present) or extractive fallback |
| `search_sop` | yes* | Matching clauses with citation, revision, coverage score |
| `get_clause`, `list_documents` | yes | Clause text; documents with revision and owner |
| `list_gaps` | yes | Questions the rules could not answer |
| `question_stats` | yes | Answered questions per clause, not-covered rate. No question text, no personal data |
| `verify_audit` | yes | Hash chain + external anchors |
| `report_gap` | no | Manual gap |

\* writes only to the audit log and gap list.

Security: bearer token (`SOP_TOKEN`; Thunderbolt sends it from the connection's Credential field), DNS-rebinding protection when `SOP_ALLOWED_HOSTS` is set, stateless HTTP.

### gateway (exists)

Data tiers with `TierViolation`, PII masking, any-llm door, SQLite audit log with hash chain and `anchor()` / `verify_anchors()` for external anchoring.

### Staff page (to build)

One mobile page, three states: question box, answer card (1–3 sentences, citation chip with revision and date, "open clause"), and a calm "not covered — ask your supervisor" card. Large type, 56 px targets, dark theme at night, works on a shared tablet. No login for the demo; a site code in production.

### Thunderbolt setup (to configure, not build)

Connection to `mcp-sop` with the token, and one skill `airside-rules` with the answering rules. Supervisors ask: "What did people ask about most this week?", "Which questions had no answer?", "What changed in revision X?".

## Question signals — the safety-analytics part without personal data

Every answered question adds one count to the clause it was answered from; every unanswered question adds to the gap list. Over weeks this shows:
- clauses people keep asking about → the rule is unclear, or the topic is risky → retrain or rewrite;
- questions with no answer → missing rules;
- spikes after a revision → the change was not understood.

This is a leading indicator the airport does not have today, and it needs no incident data.

## Corpus

1. EASA Easy Access Rules for Aerodromes, XML (machine-readable), split into articles, AMC and GM paragraphs. Keep the EASA revision date as the document version.
2. One fictional "Airport Airside Safety Rules" document written for the demo (clearly marked fictional), to show airport-specific rules on top of EU rules and how conflicts are shown.
3. Transport Canada material only for non-commercial demo use with attribution; commercial use needs permission.

## Evaluation

- 50+ questions with expected clause or `null`, including other languages.
- At least 20 of them written **by people who did not build the system** (friends, classmates, anyone who has worked airside), without access to the documents. Optional but cheap, and it answers the jury's "did you just test yourself?".

## Phase 2 (in the application as vision, not built)

1. Incident and near-miss intake linked to clauses, exported to the airport's existing SMS and ECCAIRS (E5X).
2. Federated lessons between A4I airports: only de-identified, approved summaries leave each airport.
3. Local speech input, tested in apron noise.

## Risks

| Risk | Handling |
|---|---|
| Eligibility (founding date, legal entity) unknown | Read sections 3–4 of the Terms before more work |
| Conflict of interest (employee of a company at a member airport) | Check Terms section 6 point 3; ask info@airportsforinnovation.com if unclear |
| Competitors already sell SOP-grounded AI assistants for airside | Differentiate on refusal, verified citations, audit, self-hosting, question signals, multi-company use |
| Thunderbolt not production-ready | Present as a compatible client; MCP servers work with any client |
| Reliance on answers | "Reference tool" wording, revision shown on every answer, refusal by design |
