"""SQLite engine (WAL), schema creation and the append-only audit log."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from . import models  # noqa: F401 - register tables
from .models import AuditLog

_engines: dict[str, Engine] = {}
_lock = threading.Lock()
_audit_lock = threading.Lock()

AUDIT_TRIGGERS = [
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
       BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END""",
]


def _on_connect(dbapi_conn: Any, _record: Any) -> None:
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA busy_timeout=10000")
    cur.close()


def get_engine(db_path: Path | None = None) -> Engine:
    if db_path is None:
        from ..settings import get_settings

        s = get_settings()
        s.ensure_dirs()
        db_path = s.db_path
    key = str(db_path)
    with _lock:
        eng = _engines.get(key)
        if eng is None:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            eng = create_engine(
                f"sqlite:///{db_path}", connect_args={"check_same_thread": False, "timeout": 30}
            )
            event.listen(eng, "connect", _on_connect)
            SQLModel.metadata.create_all(eng)
            _add_missing_columns(eng)
            with eng.begin() as conn:
                for trig in AUDIT_TRIGGERS:
                    conn.execute(text(trig))
            _engines[key] = eng
        return eng


def _add_missing_columns(eng: Engine) -> None:
    """Tiny forward-only migration: add columns that newer versions of a table have (nullable or with a default).

    Keeps an existing hub database working after an update without a migration tool.
    """
    with eng.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            have = {row[1] for row in conn.execute(text(f'PRAGMA table_info("{table.name}")'))}
            for col in table.columns:
                if col.name in have:
                    continue
                ddl = col.type.compile(dialect=eng.dialect)
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                if default is None and not col.nullable:
                    continue  # cannot add safely; create_all handles new tables only
                lit = "" if default is None else f" DEFAULT {_sql_literal(default)}"
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {ddl}{lit}'))


def _sql_literal(value: object) -> str:
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int | float):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def dispose_engines() -> None:
    with _lock:
        for eng in _engines.values():
            eng.dispose()
        _engines.clear()


@contextmanager
def db_session(engine: Engine | None = None) -> Iterator[Session]:
    with Session(engine or get_engine(), expire_on_commit=False) as s:
        yield s


def _hash_entry(prev_hash: str, entry: AuditLog) -> str:
    payload = json.dumps(
        [prev_hash, entry.ts.isoformat(), entry.actor, entry.action, entry.session_id,
         entry.object_type, entry.object_id, entry.details_json],
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def audit(
    actor: str,
    action: str,
    *,
    session_id: int | None = None,
    object_type: str = "",
    object_id: str | int = "",
    details: dict[str, Any] | None = None,
    engine: Engine | None = None,
) -> AuditLog:
    """Append one audit entry. Never put transcript text in `details`; use hashes or ids."""
    with _audit_lock, db_session(engine) as s:
        last = s.exec(select(AuditLog).order_by(AuditLog.id.desc()).limit(1)).first()  # type: ignore[union-attr]
        entry = AuditLog(
            actor=actor, action=action, session_id=session_id, object_type=object_type,
            object_id=str(object_id), details_json=json.dumps(details or {}, sort_keys=True),
            prev_hash=last.hash if last else "",
        )
        entry.hash = _hash_entry(entry.prev_hash, entry)
        s.add(entry)
        s.commit()
        s.refresh(entry)
        return entry


def verify_audit_chain(engine: Engine | None = None) -> bool:
    with db_session(engine) as s:
        prev = ""
        for e in s.exec(select(AuditLog).order_by(AuditLog.id)):  # type: ignore[arg-type]
            if e.prev_hash != prev or _hash_entry(prev, e) != e.hash:
                return False
            prev = e.hash
    return True
