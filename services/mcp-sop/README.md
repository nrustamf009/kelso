# SOP Copilot — cited answers from airport procedures (MCP server)

Prototype. Remote MCP server (Streamable HTTP) that returns procedure clauses
with citations. Rule enforced in the server: **no matching clause → no answer**
(`status: "no_basis"`), and the question is logged as a possible SOP gap.

Works with any MCP client: Thunderbolt (self-hosted AI client, MPL-2.0),
Claude Desktop, Claude Code. The documents in `docs/` are **synthetic demo
content, not operational guidance**.

## Tools

| Tool | Read-only | What it does |
|---|---|---|
| `search_sop(query, top_k)` | yes | BM25 search (Haystack) over clauses; returns `citation`, text, version, effective date, score |
| `get_clause(doc_id, clause)` | yes | Full text of one clause, e.g. `RS-01`, `4.2` |
| `list_documents()` | yes | Documents in the index with version, owner, status |
| `report_gap(question, comment)` | no | Logs a question the SOPs did not answer |

Every call is appended to `audit.jsonl` (time, tool, query, citations returned).
Unanswered questions go to `gaps.jsonl`.

## Run

```bash
pip install "mcp[cli]>=2.3" haystack-ai pyyaml
python server.py                     # http://127.0.0.1:8000/mcp
python test_client.py                # 13 test questions, expect 13/13
```

Environment variables: `SOP_HOST`, `SOP_PORT`, `SOP_DOCS_DIR`, `SOP_MIN_SCORE`
(default `0.68`, calibrated on the test set), `SOP_ALLOWED_HOSTS`
(comma-separated; turns on DNS-rebinding protection — set it for any non-local deployment).

## Connect to Thunderbolt

**Option A — as a user (desktop app):**
Settings → Connections → New Connection
- Name: `sop`
- Server URL: `http://localhost:8000/mcp`
- Transport: `HTTP`
- Test connection → Add Server

Desktop and mobile connect to loopback servers directly. The web app goes
through the Thunderbolt backend, which refuses loopback and private addresses,
so for the web app deploy the server on an address the backend can reach.

Then create a skill (Settings → Skills → New Skill), slug `sop-answer`,
and paste the rules from `ANSWER_RULES` in `server.py` as its instructions.

**Option B — as an admin (self-hosted backend, hosted agent):**

```bash
AGENT_ENABLED=true
AGENT_MCP_SERVERS='[{"name":"sop","url":"http://sop-copilot:8000/mcp","allowedTools":["search_sop","get_clause","list_documents"]}]'
AGENT_SYSTEM_PROMPT="<paste ANSWER_RULES>"
```

The hosted agent only offers tools marked `readOnlyHint`, which is why the
three search tools carry that annotation. The server runs in stateless mode
because Thunderbolt reuses one connection for all visitors.

## Licensing notes

- This server is separate code and does not modify Thunderbolt, so MPL-2.0
  obligations do not apply to it. If you change Thunderbolt's own files and
  distribute them, those changed files must stay under MPL-2.0 with source available.
- Do not use "Thunderbird", "Thunderbolt" or "Mozilla" in the product name or
  logo. Describing compatibility ("works with Thunderbolt") is fine.

## Next steps

1. Multilingual retrieval: add an embedding retriever (Haystack) so questions in
   other languages match English SOPs. BM25 matches words only.
2. Swap BM25 threshold for a hybrid score plus a reranker; grow the test set to 50+ questions.
3. Add the incident tools (SkySafe) to the same server, sharing the audit log.
