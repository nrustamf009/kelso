"""Delete raw audio after AUDIO_RETENTION_DAYS (default 60): hub copies, uploaded chunks, Inbox/_processed.

Transcripts and documents stay. Runs daily inside the hub; also `make retention`.
"""

from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime, timedelta

from sqlmodel import select

from ..context import Context
from ..db.engine import audit, db_session
from ..db.models import Chunk, Recording, TalkSession, utcnow

log = logging.getLogger(__name__)
AUDIO_GLOBS = ("source.*", "audio16k.wav", "archive.opus", "listen.m4a")


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def run_retention(ctx: Context, *, dry_run: bool = False, now: datetime | None = None) -> int:
    now = now or utcnow()
    cutoff = now - timedelta(days=ctx.settings.audio_retention_days)
    n = 0
    with db_session(ctx.db) as db:
        sessions = list(db.exec(select(TalkSession).where(TalkSession.audio_deleted_at.is_(None))))  # type: ignore[union-attr]
        for s in sessions:
            if _aware(s.created_at) > cutoff:
                continue
            ws = ctx.settings.data_dir / "sessions" / str(s.id)
            files = [p for g in AUDIO_GLOBS for p in ws.glob(g) if not p.name.endswith(".json")]
            n += 1
            if dry_run:
                continue
            for p in files:
                p.unlink(missing_ok=True)
            s.audio_deleted_at = now
            s.audio_path = s.archive_path = None
            db.add(s)
        old_recs = list(db.exec(select(Recording).where(Recording.created_at < cutoff)))
        for r in old_recs:
            if dry_run:
                continue
            shutil.rmtree(ctx.settings.data_dir / "recordings" / r.id, ignore_errors=True)
            for c in db.exec(select(Chunk).where(Chunk.recording_id == r.id)):
                c.path = ""
                db.add(c)
        if not dry_run:
            db.commit()
    for d in (ctx.settings.data_dir / "inbox_cache",):
        for p in d.glob("*"):
            if datetime.fromtimestamp(p.stat().st_mtime, UTC) < cutoff and not dry_run:
                p.unlink(missing_ok=True)
    if not dry_run:
        try:
            ctx.storage().purge_processed(cutoff)
        except Exception:  # noqa: BLE001 - storage offline: try again tomorrow
            log.exception("could not purge Inbox/_processed")
        if n:
            audit("system", "retention.audio_deleted",
                  details={"sessions": n, "days": ctx.settings.audio_retention_days}, engine=ctx.db)
    return n
