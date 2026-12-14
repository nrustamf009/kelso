import sqlite3

import pytest

from pmi_hub.config import Speaker, load_event
from pmi_hub.db.engine import audit, verify_audit_chain
from pmi_hub.hardware import Hardware, detect
from pmi_hub.settings import PROJECT_ROOT


def test_config_loads():
    ev = load_event(PROJECT_ROOT / "config")
    assert [r.id for r in ev.rooms] == ["A", "B", "C", "D"]
    assert ev.schedule and ev.glossary.terms
    keynote = ev.schedule[0]
    assert keynote.consent.recording and keynote.consent.ai_processing
    assert keynote.speakers[0] == Speaker("Avery Lindqvist", "Fictional Freight Co")


def test_find_session_by_room_and_time():
    from datetime import datetime

    ev = load_event(PROJECT_ROOT / "config")
    hit = ev.find_session("A", datetime(2027, 3, 12, 10, 5, tzinfo=ev.tz))
    assert hit and hit.title.startswith("Earned value")
    assert ev.find_session("A", datetime(2027, 3, 12, 15, 0, tzinfo=ev.tz)) is None


def test_hardware_detect_and_defaults():
    hw = detect()
    assert hw.kind in {"apple_silicon", "cuda", "cpu"}
    assert Hardware("apple_silicon", 32, 10).asr_engine == "mlx"
    assert Hardware("cuda", 32, 8, "RTX").asr_compute_type == "float16"
    assert Hardware("cpu", 8, 4).recommended_llm() == "qwen3:4b"


def test_db_wal_and_audit_log_is_append_only(ctx):
    e1 = audit("tester", "test.one", details={"x": 1}, engine=ctx.db)
    audit("tester", "test.two", engine=ctx.db)
    assert verify_audit_chain(ctx.db)
    con = sqlite3.connect(ctx.settings.db_path)
    assert con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("UPDATE audit_log SET actor='evil' WHERE id=?", (e1.id,))
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        con.execute("DELETE FROM audit_log")
    con.close()


def test_secrets_not_tracked():
    gi = (PROJECT_ROOT / ".gitignore").read_text()
    for pattern in (".env", "data/", "*.json.key", "service-account*.json"):
        assert pattern in gi
    assert (PROJECT_ROOT / ".env.example").exists()
