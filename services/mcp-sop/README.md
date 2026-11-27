# mcp-sop — cited answers from airport procedures

Remote MCP server (Streamable HTTP, stateless). Rule enforced in the server:
**no matching clause → no answer** (`status: "no_basis"`), and the question is
logged as an SOP gap. Documents live in `data/synthetic/sop` (synthetic demo
content, not operational guidance).

## Tools

| Tool | Read-only | What it does |
|---|---|---|
| `answer_question(question)` | yes* | Retrieve → answer (extractive, or model + verifier) → citations |
| `search_sop(query, top_k)` | yes* | Matching clauses with citation, version, effective date, coverage score |
| `get_clause(doc_id, clause)` | yes | Full clause text |
| `list_documents()` | yes | Documents with version, owner, status, retrieval mode |
| `list_gaps(limit)` | yes | Questions the procedures could not answer |
| `question_stats(top)` | yes | Answered questions per clause and not-covered rate; no question text |
| `verify_audit()` | yes | Recomputes the audit hash chain and checks external anchors |
| `report_gap(question, comment)` | no | Logs a gap by hand |

\* These tools write only to the audit log and the gap list; they never change procedures or reports.

## How retrieval decides

1. Question and clauses are normalized (stop words removed, light stemming, a small ramp glossary such as PPE, tug, GPU).
2. BM25 ranks clauses. **Coverage** = IDF-weighted share of the question's content words found in the clause. A clause passes if coverage ≥ `SOP_MIN_COVERAGE` (0.40) or, with embeddings on, cosine ≥ `SOP_EMBED_MIN` (0.82).
3. Passing clauses are ordered by reciprocal rank fusion of BM25, coverage and embeddings.
4. No passing clause → `no_basis`.

Embeddings: set `CLEARWAY_EMBED_MODEL=intfloat/multilingual-e5-small` and `pip install -e ".[embeddings]"`. Without it, only questions that share words with the procedures can match (English here).

## Answers

- `CLEARWAY_MODEL=extractive` (default): the answer is the clause's own best-matching sentences plus the citation. No model, nothing invented.
- `CLEARWAY_MODEL=ollama:llama3.1` (or any any-llm `provider:model`): the model writes the answer; the verifier checks citations were retrieved and every number appears in a cited clause; otherwise the extractive answer is returned and the rejection is logged. Tier 1 data goes to a cloud provider only if listed in `CLEARWAY_TIER1_CLOUD`.

## Run

```bash
pip install -e ".[dev,docs]"     # from the repo root
make dev                         # http://127.0.0.1:8000/mcp
make test && make eval
```

Current eval (BM25 only, no embeddings): 42/45 covered questions correct (93.3%), 12/12 "not covered" refused, 8 other-language questions skipped until embeddings are on.

## Connect to Thunderbolt

User (desktop): Settings → Connections → New Connection → URL `http://localhost:8000/mcp`, transport HTTP, Credential = the `SOP_TOKEN` value → Test connection → Add Server. Add a skill `sop-answer` with the rules from `ANSWER_RULES` in `server.py`.

Admin (hosted agent):
```bash
AGENT_ENABLED=true
AGENT_MCP_SERVERS='[{"name":"sop","url":"http://sop:8000/mcp","allowedTools":["answer_question","search_sop","get_clause","list_documents"]}]'
```
The hosted agent offers only tools marked `readOnlyHint`.

## Environment

`SOP_TOKEN` (bearer token; set it always outside a laptop), `CLEARWAY_AUDIT_ANCHORS`, `SOP_HOST`, `SOP_PORT`, `SOP_DOCS_DIR`, `SOP_MIN_COVERAGE`, `SOP_EMBED_MIN`, `SOP_ALLOWED_HOSTS` (turns on DNS-rebinding protection; set it for any non-local deployment), `CLEARWAY_MODEL`, `CLEARWAY_TIER1_CLOUD`, `CLEARWAY_EMBED_MODEL`, `CLEARWAY_AUDIT_DB`, `CLEARWAY_DATA_DB`.
