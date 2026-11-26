# Clearway — architecture

> Working name. Do not use "Thunderbird", "Thunderbolt", "Mozilla" or any airport or employer name in the product name, logo or domain. "Works with Thunderbolt" is fine.

**One line:** a self-hosted frontline copilot for airport ground operations. Staff ask procedure questions and get answers with citations, report incidents by voice and photo, and supervisors see patterns. All data stays inside the airport, any AI model can be used, a human approves every AI output, and every AI action is logged.

**Target:** Airports for Innovation, 2nd Joint Call, Challenge 1 "Data, AI & Digital Operations".
Application areas covered: 1.2 Safety and incident analytics, 1.4 Process digitalization, 1.5 AI decision support, 1.6 Knowledge management and training. Deadline: 11 January 2027, 23:59 CET. The application accepts links only (website, video), so the deliverable is a working demo plus a 3-minute video.

---

## 1. Principles

| # | Principle | What it means in code |
|---|---|---|
| P1 | **No clause, no answer** | The SOP server returns `no_basis` below a score threshold. The model is told not to guess. Unanswered questions become SOP gaps. |
| P2 | **Human approves** | AI writes drafts only. An incident report is a draft until the reporter confirms it. A supervisor approves every summary that leaves the system. |
| P3 | **Everything is logged** | Every tool call and AI output goes into an append-only, hash-chained audit log: who, what, which model, which sources, who approved. |
| P4 | **Data stays home** | Self-hosted. Personal and safety data is routed only to local models. Cloud models get only public or de-identified text. |
| P5 | **Model-agnostic** | All model calls go through one gateway (`any-llm`). Develop on Claude, demo on a local model, switch with one setting. |
| P6 | **Open protocols** | Every capability is an MCP server, so it works in Thunderbolt, Claude Desktop, Claude Code or our own web app. |
| P7 | **Clean room** | No employer or airport data, code, screenshots or branding. Synthetic data and public documents only. |
| P8 | **Just culture** | Reporting is non-punitive by default. Reporter identity is separated from the report and visible only to the safety manager role. |

---

## 2. System context

```mermaid
flowchart TB
  subgraph users[People]
    R[Ramp staff<br/>phone or tablet]
    S[Supervisor<br/>desktop]
    M[Safety manager / SOP owner]
  end

  subgraph clients[Clients]
    W[Clearway web app<br/>Next.js PWA]
    T[Thunderbolt<br/>self-hosted AI client]
  end

  subgraph core[Clearway services - all self-hosted]
    SOP[mcp-sop<br/>procedures + citations]
    INC[mcp-incidents<br/>reports, search, stats]
    REG[mcp-regwatch<br/>regulation changes]
    GW[ai-gateway<br/>any-llm + any-guardrail<br/>data-tier router]
    AUD[(audit log<br/>hash chain)]
    DB[(Postgres<br/>or SQLite in demo)]
    FS[(files<br/>photos, SOP sources)]
  end

  subgraph models[Models]
    LOC[Local model<br/>Ollama / llamafile]
    CLOUD[Cloud model<br/>optional, tier 0-1 only]
  end

  R --> W
  S --> T
  S --> W
  M --> W
  W --> SOP & INC & REG
  T --> SOP & INC & REG
  SOP & INC & REG --> GW
  SOP & INC & REG --> DB
  INC --> FS
  SOP & INC & REG & GW --> AUD
  GW --> LOC
  GW -. tier 0-1 only .-> CLOUD
```

Why two clients: Thunderbolt is a chat client for people at a desk. Ramp staff need big buttons, voice, photo and offline, so they get our own PWA. Both use the same MCP servers, so there is one source of truth.

---

## 3. Components

### 3.1 `services/mcp-sop` — procedures with citations (exists, v0.1)

Python, MCP 2.x (`MCPServer`), Streamable HTTP, stateless. Haystack (open source) for retrieval.

| Tool | Read-only | Purpose |
|---|---|---|
| `search_sop(query, top_k)` | yes | Hybrid retrieval → clauses with `citation`, version, effective date, score. `no_basis` below threshold |
| `get_clause(doc_id, clause)` | yes | Full clause text |
| `list_documents()` | yes | Index contents with version and owner |
| `report_gap(question, comment)` | no | Log an unanswered question |
| `answer_question(question, lang)` | yes | *(phase 1)* Server-side answer: retrieve → generate via gateway → verify that every sentence has a citation that exists → return answer or `no_basis` |

Phase 1 changes:
- Add an embedding retriever (multilingual model, e.g. a multilingual-e5 class model run locally) and merge with BM25 (reciprocal rank fusion). Questions in any language match English SOPs.
- `answer_question` with a citation verifier: each cited clause must be among retrieved clauses; each number in the answer must appear in a cited clause. Otherwise return `no_basis`.
- Document ingestion from PDF and DOCX, split by numbered headings. Keep `doc_id`, `clause`, `version`, `effective`, `owner`, `source_url`.
- Evaluation set of 50+ questions in `eval/sop_questions.yaml` with expected clause or `null`. CI fails below 95% clause accuracy or above 0 false answers on `null` questions.

### 3.2 `services/mcp-incidents` — reports (new)

| Tool | Read-only | Purpose |
|---|---|---|
| `draft_from_narrative(text, lang, stand?, time?)` | no | Narrative → structured draft (category, location, equipment, phase of operation, injuries yes/no, suggested severity). Runs on local model only (tier 2) |
| `submit_incident(draft_id, confirmed_fields)` | no | Reporter confirms. Status becomes `submitted`. Starts the 72-hour clock if the category is mandatory-reportable |
| `attach_photo(draft_id, file)` | no | Strip EXIF location unless the reporter opts in; store locally |
| `search_incidents(query, filters)` | yes | Free text + filters (stand, category, date range). Returns de-identified records |
| `incident_stats(group_by, period)` | yes | Counts and trends for dashboards and Thunderbolt questions |
| `get_incident(id)` | yes | One record, de-identified unless caller has `safety_manager` role |
| `deadlines()` | yes | Reports approaching the 72-hour mandatory reporting limit |
| `link_sop(incident_id)` | yes | Suggest SOP clauses related to the incident, via mcp-sop |

Taxonomy: a simplified, generic ground-handling taxonomy in `taxonomy.yaml` (categories such as ground collision, FOD, jet blast, injury to person, dangerous goods, loading error, vehicle speed, PPE). Keep it configurable so each airport can map to its own scheme. Do not copy any employer's form.

Regulatory anchor: under Regulation (EU) 376/2014 mandatory occurrences must be reported within 72 hours, and both mandatory and voluntary reporting must be supported. Ground handling activities (fuelling, loading, de-icing, towing) are in scope.

### 3.3 `services/mcp-regwatch` — regulation changes (phase 4)

| Tool | Read-only | Purpose |
|---|---|---|
| `list_changes(since)` | yes | New items from configured public sources (fixtures in the demo) |
| `impact(change_id)` | yes | Which SOP clauses are likely affected, via mcp-sop retrieval, with a short reason |
| `create_review_task(change_id, owner)` | no | Task for the SOP owner: "affects / does not affect", with a decision note |

Demo uses 5–10 fixture changes with known correct impact, so accuracy can be shown honestly.

### 3.4 `services/ai-gateway` — model router and guardrails

A small Python package used by all MCP servers. Not a separate network service in the demo.

- `any-llm` for model calls (one API for local and cloud providers).
- `any-guardrail` (or a regex + NER fallback) to detect and mask personal data before any tier 0–1 call.
- Router by **data tier**:

| Tier | Data | Allowed models |
|---|---|---|
| 0 | Public: published regulations, public SOP excerpts | Any |
| 1 | Internal, no personal data: internal SOPs, aggregated stats | Any approved by admin; cloud only with a data agreement |
| 2 | Personal or safety-sensitive: incident narratives, names, badge numbers, photos | **Local only** |
| 3 | Restricted: investigation material, medical | Local only, safety manager role only |

Every call writes an audit event with: tier, model id, provider, prompt hash, source citations, output hash, latency, approver.

### 3.5 Audit log

Append-only table `audit_event` with `prev_hash` and `hash = sha256(prev_hash + canonical_json(event))`. A `verify` command recomputes the chain. Export as JSONL for auditors. This is the feature that answers the regulated buyer's question "show me what the AI did and who approved it".

### 3.6 `apps/web` — Clearway web app (PWA)

Next.js (App Router), TypeScript, Tailwind, zod, Playwright. Same toolchain as the Guest Assist project, so patterns (i18n, privacy notes, e2e tests) can be reused. Node 24.

The web app talks to the MCP servers through a thin server-side route (`app/api/mcp/[server]`) that holds credentials, so the browser never sees tokens.

### 3.7 Thunderbolt

Self-hosted with Docker Compose for the demo. Two ways to connect:
- User: Settings → Connections → New Connection → `http://localhost:8000/mcp` (desktop app connects to loopback directly).
- Admin (hosted agent): `AGENT_MCP_SERVERS` JSON with `allowedTools`. Only tools marked `readOnlyHint` are offered, which is why read tools carry that annotation and write tools do not.
- A Thunderbolt **skill** `sop-answer` holds the answering rules for the built-in assistant.

Thunderbolt is still under security audit and not production-ready. Present it as a pilot client. Our MCP servers do not depend on it.

---

## 4. Key flows

### 4.1 Ask a procedure question

```mermaid
sequenceDiagram
  participant U as Ramp staff (PWA)
  participant SOP as mcp-sop
  participant GW as ai-gateway
  participant A as audit
  U->>SOP: answer_question("¿distancia detrás del motor?", es)
  SOP->>SOP: hybrid retrieval (BM25 + embeddings)
  alt best score < threshold
    SOP->>A: no_basis + gap
    SOP-->>U: "Not covered. Ask your supervisor." (logged as SOP gap)
  else clauses found
    SOP->>GW: generate(tier 1, clauses, question)
    GW->>A: model, prompt hash, sources
    GW-->>SOP: draft answer
    SOP->>SOP: verify citations and numbers
    SOP-->>U: answer + [RS-01 §4.2, v2.1] + "open clause"
  end
```

### 4.2 Report an incident

```mermaid
sequenceDiagram
  participant U as Reporter (PWA)
  participant INC as mcp-incidents
  participant GW as ai-gateway (local only)
  participant A as audit
  U->>INC: voice note transcript + photo + stand
  INC->>GW: draft_from_narrative (tier 2)
  GW-->>INC: structured draft + suggested severity
  INC-->>U: draft for review (every AI field marked)
  U->>INC: confirm / edit fields
  INC->>A: submitted, fields changed by human, model id
  INC-->>U: reference number, "thank you" (just culture note)
  Note over INC: if mandatory category → 72 h clock for supervisor
```

### 4.3 Supervisor question in Thunderbolt

"What keeps happening at stands 50–55 this month, and which procedures apply?"
Thunderbolt calls `incident_stats` → `search_incidents` → `link_sop` → answers with counts, examples (de-identified) and SOP citations.

---

## 5. Data model (Postgres; SQLite in demo)

```mermaid
erDiagram
  DOCUMENT ||--o{ CLAUSE : contains
  CLAUSE ||--o{ CITATION : cited_in
  INCIDENT ||--o{ ATTACHMENT : has
  INCIDENT ||--o{ INCIDENT_FIELD_CHANGE : edited_by_human
  INCIDENT }o--o{ CLAUSE : linked_to
  REG_CHANGE ||--o{ REVIEW_TASK : creates
  REVIEW_TASK }o--o{ CLAUSE : affects
  AUDIT_EVENT }o--|| ACTOR : by
  GAP }o--o| CLAUSE : resolved_by

  DOCUMENT {
    text doc_id PK
    text title
    text version
    date effective
    text owner
    text source_url
    text status
  }
  CLAUSE {
    text id PK
    text doc_id FK
    text number
    text title
    text body
    vector embedding
  }
  INCIDENT {
    uuid id PK
    text status
    text category
    text severity_ai
    text severity_human
    text stand
    timestamptz occurred_at
    timestamptz reported_at
    bool mandatory
    text narrative_masked
    uuid reporter_ref
  }
  ATTACHMENT {
    uuid id PK
    uuid incident_id FK
    text path
    bool exif_stripped
  }
  INCIDENT_FIELD_CHANGE {
    uuid id PK
    uuid incident_id FK
    text field
    text ai_value
    text human_value
  }
  REG_CHANGE {
    uuid id PK
    text source
    text title
    date published
    text url
    text summary
  }
  REVIEW_TASK {
    uuid id PK
    uuid change_id FK
    text owner
    text decision
    text note
  }
  GAP {
    uuid id PK
    text question
    text lang
    timestamptz ts
    text status
  }
  AUDIT_EVENT {
    bigint seq PK
    timestamptz ts
    text actor
    text tool
    int tier
    text model
    text input_hash
    text output_hash
    text sources
    text approved_by
    text prev_hash
    text hash
  }
  ACTOR {
    text id PK
    text role
  }
```

`reporter_ref` points to a separate identity table readable only by `safety_manager`.

---

## 6. Roles (RBAC)

| Role | Can |
|---|---|
| `reporter` | Ask SOP questions, create and confirm own reports, see own reports |
| `supervisor` | Everything above + see de-identified reports and stats for their area, deadlines, approve shift summaries |
| `safety_manager` | Everything + identities, severity overrides, investigation tier 3 |
| `sop_owner` | Gaps, regulation review tasks, publish new SOP versions |
| `auditor` | Read-only audit log and exports |
| `admin` | Models, tiers, users, sources |

Auth: OIDC (Keycloak in the demo, the same IdP Thunderbolt uses by default). Demo users are seeded per role.

---

## 7. Design

### 7.1 Direction: "calm operations"

The ramp is loud, bright, wet and fast. The interface should feel like good aviation signage: high contrast, few words, one obvious action per screen. No decoration. Confidence comes from clarity and from always showing the source.

- **Outdoor first:** contrast at least WCAG AA, aim for AAA on primary text. Works in direct sunlight and at night. A dark theme is the default for night shifts (auto by time or system setting).
- **Gloves and one hand:** tap targets at least 56 px, primary actions in the bottom third of the screen, no hover-only controls, no small toggles.
- **Few words:** button labels are verbs ("Report", "Ask", "Send"). Plain language, short sentences.
- **Always show the source:** every AI answer shows its citation chip; tapping it opens the clause. Every AI-filled field shows a small "AI" marker until a human confirms it.
- **Honest states:** clear empty, loading, offline and "not covered" screens. "Not covered" is a normal, respectful outcome, not an error.

### 7.2 Tokens

| Token | Light | Dark | Use |
|---|---|---|---|
| `bg` | `#F7F8FA` | `#0B0F14` | App background |
| `surface` | `#FFFFFF` | `#141A22` | Cards |
| `text` | `#0B1220` | `#F2F5F9` | Primary text |
| `text-muted` | `#4A5565` | `#A7B1BF` | Secondary text |
| `primary` | `#0B5FFF` | `#5B8CFF` | Main actions, links |
| `safety-red` | `#C8102E` | `#FF5A6A` | Stop, critical severity |
| `safety-amber` | `#B45309` | `#FFB020` | Caution, deadlines |
| `safety-green` | `#0F7B3E` | `#3CCB7F` | Confirmed, safe |
| `ai` | `#6D28D9` | `#B794F6` | "AI suggested" markers only |
| `radius` | 14 px | 14 px | Cards and buttons |

Severity is never shown by color alone: always color + icon + word.

Type: Inter (variable) for UI, tabular numbers for times and counts; JetBrains Mono for citations and reference numbers. Base size 17 px on mobile, 15 px on desktop. Line height 1.5.

Icons: Lucide, outline, 24 px.

Motion: 150–200 ms, ease-out, only for state changes (sent, confirmed). Respect reduced motion.

### 7.3 Screens

**PWA (ramp staff), bottom navigation: Ask · Report · My reports**

1. **Ask** — large text field with mic button; recent questions; language auto-detected. Answer card: 1–3 short sentences, citation chips below (`RS-01 §4.2 · v2.1 · effective 1 Sep 2026`), "Open clause" and "This didn't help" (logs a gap). Not-covered card: neutral icon, "The procedures don't cover this. Ask your supervisor.", button "Call supervisor".
2. **Report** — one big mic button "Tell us what happened", photo button, stand picker (recent stands first), time defaults to now. After speaking: draft review screen, each field as a row with value and "AI" marker, tap to edit. Bottom: "Send report". Confirmation: reference number, just-culture message, "What happens next".
3. **My reports** — list with status chips (Draft, Sent, In review, Closed).
4. **Offline** — banner "Offline. Your report is saved and will send when you're back online." Ask works from a cached SOP index with a local model on tablets.

**Console (supervisor, safety manager, SOP owner), left sidebar**

1. **Overview** — 4 tiles: reports this week, mandatory reports due in < 24 h (amber), open SOP gaps, regulation changes to review. Trend chart by category. "Hotspots" list by stand.
2. **Reports** — table with filters; detail drawer with timeline, human vs AI field changes, linked SOP clauses, photos.
3. **SOP gaps** — questions nobody could answer, grouped by topic, with count and "Create SOP update".
4. **Regulation changes** — list with impact (affected clauses), decision buttons "Affects / Does not affect" + note.
5. **Audit** — searchable log, chain status "Verified ✓ 12,481 events", export.
6. **Settings** — models and tiers matrix (which model may see which tier), users and roles, sources.

### 7.4 Brand

Name placeholder "Clearway" (an aviation term for an obstacle-free area beyond the runway). Logo: a simple wordmark plus a mark of two parallel lines with a gap, like runway edge lines. Check name availability before using it publicly.

---

## 8. Repository layout

```
clearway/
  ARCHITECTURE.md          this file
  CLAUDE.md                rules for Claude Code
  docs/
    PLAN.md                phases, tasks, acceptance criteria
    DEMO_SCRIPT.md         3-minute video script        (phase 5)
    GOVERNANCE.md          tiers, roles, audit, AI Act position (phase 3)
  services/
    mcp-sop/               exists (v0.1)
    mcp-incidents/         phase 2
    mcp-regwatch/          phase 4
    gateway/               shared python package: any-llm, guardrail, tiers, audit
  apps/
    web/                   Next.js PWA + console
  data/
    synthetic/             synthetic SOPs, incidents, regulation fixtures
  eval/
    sop_questions.yaml
  infra/
    docker-compose.yml     postgres, keycloak, ollama, mcp servers, web, thunderbolt
```

---

## 9. Non-functional requirements

| Area | Target for the demo |
|---|---|
| Answer latency | < 4 s on a laptop with a local 7–8B model; < 2 s with a cloud model for tier 0–1 |
| SOP accuracy | ≥ 95% correct clause on the eval set; 0 answers on "not covered" questions |
| Report time | < 2 minutes from opening the app to "Sent" for a typical event |
| Languages | English, French, Spanish, Russian, Arabic, Hindi, Punjabi, Tagalog, Mandarin in the demo |
| Offline | Report drafts saved locally and synced; Ask works on a tablet with a cached index |
| Accessibility | WCAG 2.2 AA, screen reader labels, 56 px tap targets |
| Privacy | No tracking, no third-party analytics, EXIF location stripped by default, reporter identity separated |

---

## 10. Risks and open questions

- **Employer IP and data.** Build from scratch. Do not reuse the SkySafe code (it contains employer branding) or any employer form, SOP or photo. Check the employment agreement for outside-work clauses.
- **Eligibility.** Read sections 3–4 of the A4I Terms (legal entity, founding date) before investing more time.
- **Model quality offline.** Small local models may misclassify severity. Severity is always a suggestion that a human confirms.
- **Thunderbolt maturity.** Pilot only. Keep the MCP servers client-agnostic.
- **Retrieval across languages.** BM25 alone cannot match a Spanish question to an English clause. Phase 1 adds embeddings; measure it.
- **Name and trademarks.** "Clearway" is a placeholder; check before using it publicly.
