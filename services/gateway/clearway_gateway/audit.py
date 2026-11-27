"""Append-only, hash-chained audit log in SQLite.

hash = sha256(prev_hash + canonical_json(event)). Changing or deleting any past
row breaks the chain from that row on, and verify() reports where.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

GENESIS = "0" * 64
_FIELDS = ("ts", "actor", "tool", "status", "tier", "model", "input_hash", "output_hash", "sources", "approved_by", "detail")


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical(event: dict) -> str:
    return json.dumps({k: event.get(k) for k in _FIELDS}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


@dataclass
class VerifyResult:
    ok: bool
    events: int
    first_bad_seq: int | None = None


class AuditLog:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path or os.getenv("CLEARWAY_AUDIT_DB", "clearway_audit.db"))
        self._lock = threading.Lock()
        with self._conn() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS audit_event (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT, actor TEXT, tool TEXT, status TEXT, tier INTEGER, model TEXT,
                    input_hash TEXT, output_hash TEXT, sources TEXT, approved_by TEXT, detail TEXT,
                    prev_hash TEXT NOT NULL, hash TEXT NOT NULL)"""
            )

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def record(
        self,
        *,
        tool: str,
        status: str,
        actor: str = "anonymous",
        tier: int | None = None,
        model: str | None = None,
        input_text: str | None = None,
        output_text: str | None = None,
        sources: list[str] | None = None,
        approved_by: str | None = None,
        detail: dict | None = None,
    ) -> dict:
        event = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "actor": actor,
            "tool": tool,
            "status": status,
            "tier": tier,
            "model": model,
            "input_hash": sha(input_text) if input_text is not None else None,
            "output_hash": sha(output_text) if output_text is not None else None,
            "sources": json.dumps(sources or [], ensure_ascii=False),
            "approved_by": approved_by,
            "detail": json.dumps(detail or {}, ensure_ascii=False, sort_keys=True),
        }
        with self._lock, self._conn() as c:
            row = c.execute("SELECT hash FROM audit_event ORDER BY seq DESC LIMIT 1").fetchone()
            prev = row[0] if row else GENESIS
            h = sha(prev + _canonical(event))
            cur = c.execute(
                f"INSERT INTO audit_event ({','.join(_FIELDS)}, prev_hash, hash) VALUES ({','.join('?' * (len(_FIELDS) + 2))})",
                [event[k] for k in _FIELDS] + [prev, h],
            )
            event.update(seq=cur.lastrowid, prev_hash=prev, hash=h)
        return event

    def verify(self) -> VerifyResult:
        prev = GENESIS
        n = 0
        with self._conn() as c:
            rows = c.execute(f"SELECT seq, {','.join(_FIELDS)}, prev_hash, hash FROM audit_event ORDER BY seq").fetchall()
        for row in rows:
            seq = row[0]
            event = dict(zip(_FIELDS, row[1 : 1 + len(_FIELDS)], strict=True))
            prev_hash, h = row[-2], row[-1]
            if prev_hash != prev or sha(prev + _canonical(event)) != h:
                return VerifyResult(False, n, seq)
            prev = h
            n += 1
        return VerifyResult(True, n)

    # ---- external anchoring -------------------------------------------------
    # The chain alone is tamper-evident only against partial edits: someone with
    # write access could rebuild the whole chain. Anchors close that gap: the head
    # hash is copied out (to a file here; in production to WORM storage, a signed
    # email to the safety manager, or an RFC 3161 timestamp service). Rewriting
    # history then no longer matches the anchors held elsewhere.

    def head(self) -> tuple[int, str]:
        with self._conn() as c:
            row = c.execute("SELECT seq, hash FROM audit_event ORDER BY seq DESC LIMIT 1").fetchone()
        return (row[0], row[1]) if row else (0, GENESIS)

    def anchor(self, path: str | Path) -> dict:
        seq, h = self.head()
        rec = {"ts": datetime.now(UTC).isoformat(timespec="seconds"), "seq": seq, "head_hash": h}
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        return rec

    def verify_anchors(self, path: str | Path) -> dict:
        chain = self.verify()
        if not Path(path).exists():
            return {"ok": chain.ok, "chain_ok": chain.ok, "anchors": 0, "mismatch_seq": None}
        with self._conn() as c:
            hashes = dict(c.execute("SELECT seq, hash FROM audit_event").fetchall())
        n = 0
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            a = json.loads(line)
            n += 1
            if a["seq"] and hashes.get(a["seq"]) != a["head_hash"]:
                return {"ok": False, "chain_ok": chain.ok, "anchors": n, "mismatch_seq": a["seq"]}
        return {"ok": chain.ok, "chain_ok": chain.ok, "anchors": n, "mismatch_seq": None}

    def tail(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute("SELECT * FROM audit_event ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
