"""mcp-sop - cited answers from airport procedures (MCP, Streamable HTTP).

Works with any MCP client: Thunderbolt (Settings -> Connections -> New Connection),
Claude Desktop, Claude Code, or the Clearway web app.

Rules enforced here, not left to the client:
- no clause above threshold -> status "no_basis", and the question is logged as an SOP gap
- answers from a model are verified (citations retrieved, numbers present) or replaced
  by the extractive answer
- every call goes into the hash-chained audit log (clearway_gateway.AuditLog)
"""

from __future__ import annotations

import hmac
import json
import os
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

import answer as ans
from clearway_gateway import AuditLog, Gateway, Tier
from ingest import load_dir
from retrieval import Index, load_embedder

ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = Path(os.getenv("SOP_DOCS_DIR", ROOT / "data" / "synthetic" / "sop"))
ACTOR = os.getenv("SOP_ACTOR", "mcp-client")
ANCHORS = os.getenv("CLEARWAY_AUDIT_ANCHORS", "clearway_audit_anchors.jsonl")
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)  # tools only log, never change data

ANSWER_RULES = """You answer questions about airport ground procedures (SOPs).
1. Prefer answer_question. If you use search_sop, use only the clauses it returns.
2. Put the citation after every factual sentence, exactly as given, e.g. [RS-01 §4.2, v2.1].
3. Never add numbers, limits or steps that are not in the returned text.
4. If the status is "no_basis", say the procedures do not cover this and the user should
   ask their supervisor. Do not guess.
5. If clauses from different documents conflict, show both and say so.
"""


class Gaps:
    def __init__(self, path: str):
        self.path = path
        with sqlite3.connect(path) as c:
            c.execute("CREATE TABLE IF NOT EXISTS sop_gap (id INTEGER PRIMARY KEY, ts TEXT, question TEXT, "
                      "comment TEXT, source TEXT, status TEXT DEFAULT 'open')")

    def add(self, question: str, comment: str, source: str) -> int:
        with sqlite3.connect(self.path) as c:
            cur = c.execute("INSERT INTO sop_gap (ts, question, comment, source) VALUES (?,?,?,?)",
                            (datetime.now(UTC).isoformat(timespec="seconds"), question, comment, source))
            return cur.lastrowid

    def list(self, status: str = "open", limit: int = 100) -> list[dict]:
        with sqlite3.connect(self.path) as c:
            c.row_factory = sqlite3.Row
            rows = c.execute("SELECT * FROM sop_gap WHERE status=? ORDER BY id DESC LIMIT ?", (status, limit))
            return [dict(r) for r in rows]


def build():
    docs, clauses = load_dir(DOCS_DIR)
    index = Index(clauses, embedder=load_embedder())
    audit = AuditLog()
    gaps = Gaps(os.getenv("CLEARWAY_DATA_DB", "clearway_data.db"))
    return docs, index, audit, gaps, Gateway(audit)


DOCS, INDEX, AUDIT, GAPS, GATEWAY = build()

mcp = MCPServer(
    name="sop",
    title="SOP Copilot",
    description="Cited answers from airport ground procedures. No clause, no answer.",
    instructions=ANSWER_RULES,
    version="0.2.0",
)


def _no_basis(question: str, tool: str) -> dict:
    gap_id = GAPS.add(question, "no clause above threshold", tool)
    AUDIT.record(tool=tool, status="no_basis", actor=ACTOR, tier=int(Tier.INTERNAL), model=INDEX.mode,
                 input_text=question, detail={"gap_id": gap_id})
    return {"status": "no_basis", "results": [],
            "message": "The procedures do not cover this. Ask your supervisor. Logged as a possible SOP gap."}


@mcp.tool(annotations=READ_ONLY, description=(
    "Search airport procedures (SOPs) and return matching clauses with citations. "
    "If status is 'no_basis', the procedures do not cover the question: do not guess."))
def search_sop(query: str, top_k: int = 4) -> dict:
    hits = INDEX.search(query, max(1, min(top_k, 8)))
    if not hits:
        return _no_basis(query, "search_sop")
    cites = [h.clause.citation for h in hits]
    AUDIT.record(tool="search_sop", status="ok", actor=ACTOR, tier=int(Tier.INTERNAL), model=INDEX.mode,
                 input_text=query, sources=cites)
    return {"status": "ok", "retrieval": INDEX.mode, "results": [h.to_dict() for h in hits]}


@mcp.tool(annotations=READ_ONLY, description=(
    "Answer a procedure question with citations. Returns status 'ok' with answer and citations, "
    "or 'no_basis' when the procedures do not cover it. Answers are verified before they are returned."))
def answer_question(question: str) -> dict:
    hits = INDEX.search(question, 4)
    if not hits:
        return _no_basis(question, "answer_question")
    if GATEWAY.uses_model:
        def generate(system, user, sources):
            return GATEWAY.complete(system=system, user=user, tier=Tier.INTERNAL, actor=ACTOR,
                                    tool="answer_question.generate", sources=sources)
        result = ans.with_model(question, hits, generate)
        if result.status == "no_basis":
            return _no_basis(question, "answer_question")
    else:
        result = ans.extractive(question, hits)
    AUDIT.record(tool="answer_question", status=result.mode, actor=ACTOR, tier=int(Tier.INTERNAL),
                 model=GATEWAY.model, input_text=question, output_text=result.text, sources=result.citations,
                 detail={"verifier": result.problems} if result.problems else None)
    out = result.to_dict()
    out["clauses"] = [h.to_dict() for h in hits[:2]]
    return out


@mcp.tool(annotations=READ_ONLY, description="Full text of one clause, e.g. doc_id='RS-01', clause='4.2'.")
def get_clause(doc_id: str, clause: str) -> dict:
    c = INDEX.by_key.get((doc_id.strip().upper(), clause.strip().rstrip(".")))
    AUDIT.record(tool="get_clause", status="ok" if c else "not_found", actor=ACTOR,
                 input_text=f"{doc_id}:{clause}", sources=[c.citation] if c else [])
    return {"status": "ok", **c.to_dict()} if c else {"status": "not_found"}


@mcp.tool(annotations=READ_ONLY, description="List procedure documents with version, effective date and owner.")
def list_documents() -> dict:
    AUDIT.record(tool="list_documents", status="ok", actor=ACTOR)
    return {"retrieval": INDEX.mode, "documents": [
        {"id": d.id, "title": d.title, "version": d.version, "effective": d.effective, "owner": d.owner,
         "status": d.status, "clauses": d.clauses} for d in DOCS.values()]}


@mcp.tool(annotations=READ_ONLY, description="Open SOP gaps: questions the procedures could not answer.")
def list_gaps(limit: int = 50) -> dict:
    AUDIT.record(tool="list_gaps", status="ok", actor=ACTOR)
    return {"gaps": GAPS.list(limit=max(1, min(limit, 200)))}


@mcp.tool(description="Record a question the procedures did not answer well, so the SOP owner can fix it.")
def report_gap(question: str, comment: str = "") -> dict:
    gap_id = GAPS.add(question, comment, "report_gap")
    AUDIT.record(tool="report_gap", status="ok", actor=ACTOR, input_text=question, detail={"gap_id": gap_id})
    return {"status": "logged", "gap_id": gap_id}


@mcp.tool(annotations=READ_ONLY, description="Check the audit log hash chain. Returns ok, number of events.")
def verify_audit() -> dict:
    r = AUDIT.verify()
    a = AUDIT.verify_anchors(ANCHORS)
    return {"ok": r.ok and a["ok"], "events": r.events, "first_bad_seq": r.first_bad_seq,
            "anchors": a["anchors"], "anchor_mismatch_seq": a["mismatch_seq"]}


@mcp.tool(annotations=READ_ONLY, description=(
    "What staff ask about: answered questions per procedure clause and the share of questions the "
    "procedures could not answer. A leading safety indicator: many questions on one clause means the "
    "clause is unclear or the topic is risky. Contains no question text and no personal data."))
def question_stats(top: int = 10) -> dict:
    with sqlite3.connect(AUDIT.path) as c:
        rows = c.execute("SELECT status, sources FROM audit_event WHERE tool IN ('answer_question','search_sop')").fetchall()
    per_clause: Counter = Counter()
    answered = unanswered = 0
    for status, sources in rows:
        if status == "no_basis":
            unanswered += 1
            continue
        answered += 1
        cites = json.loads(sources or "[]")
        if cites:
            per_clause[cites[0]] += 1  # count the top clause once per question
    total = answered + unanswered
    AUDIT.record(tool="question_stats", status="ok", actor=ACTOR)
    return {"questions": total, "answered": answered, "not_covered": unanswered,
            "not_covered_rate": round(unanswered / total, 3) if total else 0.0,
            "top_clauses": [{"citation": k, "questions": v} for k, v in per_clause.most_common(max(1, min(top, 50)))]}


@mcp.prompt(description="Answering rules for cited SOP answers.")
def sop_answer_rules() -> str:
    return ANSWER_RULES


def security() -> TransportSecuritySettings:
    hosts = [h.strip() for h in os.getenv("SOP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        return TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[])
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


class BearerAuth:
    """Require 'Authorization: Bearer <SOP_TOKEN>' on every request when SOP_TOKEN is set.
    Thunderbolt sends this from the connection's Credential field."""

    def __init__(self, app, token: str):
        self.app, self.token = app, token.encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            auth = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(auth, b"Bearer " + self.token):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
        await self.app(scope, receive, send)


def app():
    inner = mcp.streamable_http_app(stateless_http=True, transport_security=security())
    token = os.getenv("SOP_TOKEN", "").strip()
    return BearerAuth(inner, token) if token else inner


if __name__ == "__main__":
    import uvicorn

    host, port = os.getenv("SOP_HOST", "127.0.0.1"), int(os.getenv("SOP_PORT", "8000"))
    auth = "bearer token" if os.getenv("SOP_TOKEN") else "NO AUTH (set SOP_TOKEN)"
    print(f"mcp-sop: http://{host}:{port}/mcp | {len(INDEX.clauses)} clauses, {len(DOCS)} docs | "
          f"retrieval={INDEX.mode} | model={GATEWAY.model} | {auth}")
    uvicorn.run(app(), host=host, port=port, log_level="warning")
