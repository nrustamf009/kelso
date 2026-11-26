"""SOP Copilot - MCP server for cited answers from airport procedures.

Runs as a remote MCP server (Streamable HTTP) so any MCP client can use it:
Thunderbolt (Settings -> add MCP server URL), Claude Desktop, Claude Code, etc.

Rule enforced by the server: no matching clause -> no answer ("no_basis").
Every tool call is written to audit.jsonl (who asked what, which clauses came back).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import yaml
from haystack import Document
from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
from haystack.document_stores.in_memory import InMemoryDocumentStore
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

BASE = Path(__file__).parent
DOCS_DIR = Path(os.getenv("SOP_DOCS_DIR", BASE / "docs"))
AUDIT_LOG = Path(os.getenv("SOP_AUDIT_LOG", BASE / "audit.jsonl"))
GAPS_LOG = Path(os.getenv("SOP_GAPS_LOG", BASE / "gaps.jsonl"))
MIN_SCORE = float(os.getenv("SOP_MIN_SCORE", "0.68"))

HEADING = re.compile(r"^(#{2,3})\s+([\d.]+)\s+(.*)$")

ANSWER_RULES = """You answer questions about airport ground procedures (SOPs).
Rules:
1. Always call search_sop first. Use only the clauses it returns.
2. Put a citation after every factual sentence, exactly as given in the
   `citation` field, for example [RS-01 §4.2, v2.1].
3. Never add numbers, limits or steps that are not in the returned text.
4. If search_sop returns status "no_basis", say that the procedures do not
   cover this, tell the user to ask their supervisor, and do not guess.
5. If clauses from different documents conflict, show both and say so.
6. Keep answers short: what to do, then the citation.
"""


# ---------- loading and indexing ----------

def parse_doc(path: Path) -> tuple[dict, list[dict]]:
    raw = path.read_text(encoding="utf-8")
    _, fm, body = raw.split("---", 2)
    meta = yaml.safe_load(fm)
    clauses: list[dict] = []
    current = None
    for line in body.splitlines():
        m = HEADING.match(line.strip())
        if m:
            if current and current["text"].strip():
                clauses.append(current)
            current = {"clause": m.group(2).rstrip("."), "title": m.group(3).strip(), "text": ""}
        elif current is not None:
            current["text"] += line.strip() + " "
    if current and current["text"].strip():
        clauses.append(current)
    return meta, clauses


def build_index() -> tuple[InMemoryDocumentStore, dict, dict]:
    store = InMemoryDocumentStore()
    docs_meta: dict = {}
    by_key: dict = {}
    hay_docs = []
    for path in sorted(DOCS_DIR.glob("*.md")):
        meta, clauses = parse_doc(path)
        doc_id = str(meta["id"])
        docs_meta[doc_id] = {**meta, "file": path.name, "clauses": len(clauses)}
        for c in clauses:
            citation = f"[{doc_id} §{c['clause']}, v{meta['version']}]"
            record = {
                "doc_id": doc_id,
                "doc_title": meta["title"],
                "clause": c["clause"],
                "clause_title": c["title"],
                "version": str(meta["version"]),
                "effective": str(meta["effective"]),
                "citation": citation,
                "text": c["text"].strip(),
            }
            by_key[(doc_id, c["clause"])] = record
            hay_docs.append(Document(content=f"{c['title']}. {record['text']}", meta=record))
    store.write_documents(hay_docs)
    return store, docs_meta, by_key


STORE, DOCS_META, BY_KEY = build_index()
RETRIEVER = InMemoryBM25Retriever(STORE, scale_score=True)


def audit(tool: str, args: dict, result_cites: list[str], status: str) -> None:
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": tool,
        "args": args,
        "status": status,
        "citations": result_cites,
        "index_hash": hashlib.sha256(json.dumps(sorted(DOCS_META)).encode()).hexdigest()[:12],
    }
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def log_gap(question: str, comment: str, source: str) -> None:
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "question": question,
        "comment": comment,
        "source": source,
    }
    with GAPS_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


# ---------- MCP server ----------

allowed = [h.strip() for h in os.getenv("SOP_ALLOWED_HOSTS", "").split(",") if h.strip()]
security = (
    TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed, allowed_origins=[])
    if allowed
    else TransportSecuritySettings(enable_dns_rebinding_protection=False)
)

mcp = MCPServer(
    name="sop-copilot",
    title="SOP Copilot",
    description="Cited answers from airport ground procedures. No clause, no answer.",
    instructions=ANSWER_RULES,
    version="0.1.0",
)


@mcp.tool(annotations=READ_ONLY, description=(
    "Search airport procedures (SOPs) and return the matching clauses with citations. "
    "Call this before answering any procedure question. "
    "If status is 'no_basis', the procedures do not cover the question: do not guess."
))
def search_sop(query: str, top_k: int = 4) -> dict:
    top_k = max(1, min(top_k, 8))
    docs = RETRIEVER.run(query=query, top_k=top_k)["documents"]
    results = [
        {**{k: d.meta[k] for k in ("citation", "doc_id", "doc_title", "clause", "clause_title", "version", "effective", "text")},
         "score": round(d.score or 0, 3)}
        for d in docs
        if (d.score or 0) >= MIN_SCORE
    ]
    if not results:
        log_gap(query, "no clause above threshold", "search_sop")
        audit("search_sop", {"query": query}, [], "no_basis")
        return {
            "status": "no_basis",
            "message": "No procedure clause matches this question. Tell the user to ask their supervisor. The question was logged as a possible SOP gap.",
            "results": [],
        }
    audit("search_sop", {"query": query}, [r["citation"] for r in results], "ok")
    return {"status": "ok", "rules": ANSWER_RULES, "results": results}


@mcp.tool(annotations=READ_ONLY, description="Get the full text of one clause, for example doc_id='RS-01', clause='4.2'.")
def get_clause(doc_id: str, clause: str) -> dict:
    rec = BY_KEY.get((doc_id.strip().upper(), clause.strip().rstrip(".")))
    audit("get_clause", {"doc_id": doc_id, "clause": clause}, [rec["citation"]] if rec else [], "ok" if rec else "not_found")
    if not rec:
        return {"status": "not_found", "message": f"Clause {clause} not found in {doc_id}."}
    return {"status": "ok", **rec}


@mcp.tool(annotations=READ_ONLY, description="List the procedure documents in the index with version, effective date and owner.")
def list_documents() -> dict:
    audit("list_documents", {}, [], "ok")
    return {
        "documents": [
            {k: str(v) for k, v in m.items() if k in ("id", "title", "version", "effective", "owner", "status", "clauses")}
            for m in DOCS_META.values()
        ]
    }


@mcp.tool(description="Record a question the procedures did not answer well, so the SOP owner can fix the gap.")
def report_gap(question: str, comment: str = "") -> dict:
    log_gap(question, comment, "report_gap")
    audit("report_gap", {"question": question}, [], "ok")
    return {"status": "logged"}


@mcp.prompt(description="Answering rules for cited SOP answers.")
def sop_answer_rules() -> str:
    return ANSWER_RULES


if __name__ == "__main__":
    import anyio

    host = os.getenv("SOP_HOST", "127.0.0.1")
    port = int(os.getenv("SOP_PORT", "8000"))
    print(f"SOP Copilot MCP: http://{host}:{port}/mcp  ({len(BY_KEY)} clauses from {len(DOCS_META)} documents)")
    anyio.run(lambda: mcp.run_streamable_http_async(host=host, port=port, stateless_http=True, transport_security=security))
