"""Job queue in a SQLite table (no Redis). Lanes: `asr` (one GPU/ANE job at a time), `llm`, `io`."""

from __future__ import annotations

import threading
from datetime import timedelta

from sqlalchemy import text
from sqlmodel import select

from ..context import Context
from ..db.engine import db_session
from ..db.models import STEP_LANE, Job, utcnow

_claim_lock = threading.Lock()


def enqueue(ctx: Context, step: str, *, session_id: int | None = None, recording_id: str | None = None,
            delay_s: float = 0) -> Job:
    job = Job(session_id=session_id, recording_id=recording_id, step=step, lane=STEP_LANE[step],
              max_attempts=ctx.settings.job_max_attempts, not_before=utcnow() + timedelta(seconds=delay_s))
    with db_session(ctx.db) as db:
        # one active job per (session, step): re-enqueue is idempotent
        existing = db.exec(select(Job).where(Job.session_id == session_id, Job.recording_id == recording_id,
                                             Job.step == step, Job.status.in_(["queued", "running"]))).first()  # type: ignore[attr-defined]
        if existing:
            return existing
        db.add(job)
        db.commit()
        db.refresh(job)
        return job


def claim(ctx: Context, lane: str, worker: str = "") -> Job | None:
    """Atomically take the oldest due job of a lane."""
    now = utcnow()
    with _claim_lock, db_session(ctx.db) as db:
        job = db.exec(select(Job).where(Job.lane == lane, Job.status == "queued", Job.not_before <= now)
                      .order_by(Job.id).limit(1)).first()  # type: ignore[arg-type]
        if job is None:
            return None
        res = db.connection().execute(
            text("UPDATE job SET status='running', started_at=:now, attempts=attempts+1 "
                 "WHERE id=:id AND status='queued'"), {"now": now, "id": job.id})
        db.commit()
        if res.rowcount != 1:
            return None
        return db.get(Job, job.id, populate_existing=True)


def finish(ctx: Context, job_id: int) -> None:
    with db_session(ctx.db) as db:
        job = db.get(Job, job_id)
        assert job is not None
        job.status, job.finished_at, job.error = "done", utcnow(), None
        db.add(job)
        db.commit()


def fail(ctx: Context, job_id: int, error: str) -> bool:
    """Record a failure. Returns True if the job will be retried (with backoff)."""
    with db_session(ctx.db) as db:
        job = db.get(Job, job_id)
        assert job is not None
        job.error = error[:1000]
        if job.attempts < job.max_attempts:
            job.status = "queued"
            job.not_before = utcnow() + timedelta(seconds=min(300, 10 * 3 ** (job.attempts - 1)))
            retry = True
        else:
            job.status, job.finished_at = "failed", utcnow()
            retry = False
        db.add(job)
        db.commit()
        return retry


def recover_stale(ctx: Context) -> int:
    """After a crash/restart: jobs left `running` go back to the queue."""
    with db_session(ctx.db) as db:
        jobs = list(db.exec(select(Job).where(Job.status == "running")))
        for j in jobs:
            j.status = "queued"
            db.add(j)
        db.commit()
        return len(jobs)


def queue_counts(ctx: Context) -> dict[str, int]:
    with db_session(ctx.db) as db:
        rows = db.connection().execute(
            text("SELECT lane, COUNT(*) FROM job WHERE status IN ('queued','running') GROUP BY lane")).all()
    return {lane: n for lane, n in rows}
