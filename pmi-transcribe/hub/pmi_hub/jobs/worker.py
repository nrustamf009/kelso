"""Workers: one thread per lane, plus the Drive Inbox watcher and daily retention.

All run inside the web server process (`make dev`), so volunteers start one thing.
"""

from __future__ import annotations

import logging
import threading
import time

from ..context import Context
from ..db.engine import db_session
from ..db.models import Job, Status
from ..pipeline.steps import run_step
from ..sessions import set_status
from . import queue

log = logging.getLogger(__name__)
LANES = ("io", "asr", "llm")


def process_job(ctx: Context, job: Job) -> None:
    try:
        if job.step == "assemble":
            from ..api.recordings import assemble_recording

            sid = assemble_recording(ctx, job.recording_id or "")
            nxt, session_id = ("normalize", sid) if sid else (None, None)
        else:
            assert job.session_id is not None
            session_id = job.session_id
            nxt = run_step(ctx, session_id, job.step)
        queue.finish(ctx, job.id)
        if nxt and session_id:
            queue.enqueue(ctx, nxt, session_id=session_id)
    except Exception as e:  # noqa: BLE001 - every failure is recorded, never crashes the worker
        log.exception("job %s (%s) failed", job.id, job.step)
        will_retry = queue.fail(ctx, job.id, f"{type(e).__name__}: {e}")
        if not will_retry and job.session_id:
            set_status(ctx, job.session_id, Status.FAILED, failed_step=job.step, error=str(e)[:500])


def drain(ctx: Context, max_jobs: int = 1000, *, include_delayed: bool = False) -> int:
    """Run queued jobs synchronously until none are due (tests, CLI). Returns jobs processed."""
    n = 0
    while n < max_jobs:
        job = None
        for lane in LANES:
            job = queue.claim(ctx, lane, "drain")
            if job:
                break
        if job is None:
            if include_delayed and _make_due(ctx):
                continue
            return n
        process_job(ctx, job)
        n += 1
    return n


def _make_due(ctx: Context) -> bool:
    from ..db.models import utcnow

    with db_session(ctx.db) as db:
        from sqlmodel import select

        jobs = list(db.exec(select(Job).where(Job.status == "queued")))
        for j in jobs:
            j.not_before = utcnow()
            db.add(j)
        db.commit()
        return bool(jobs)


class Workers:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        n = queue.recover_stale(self.ctx)
        if n:
            log.info("re-queued %d interrupted job(s)", n)
        for lane in LANES:
            t = threading.Thread(target=self._lane_loop, args=(lane,), name=f"worker-{lane}", daemon=True)
            t.start()
            self.threads.append(t)
        t = threading.Thread(target=self._housekeeping, name="housekeeping", daemon=True)
        t.start()
        self.threads.append(t)

    def shutdown(self, timeout: float = 5) -> None:
        self.stop.set()
        for t in self.threads:
            t.join(timeout)

    def _lane_loop(self, lane: str) -> None:
        while not self.stop.is_set():
            try:
                job = queue.claim(self.ctx, lane, threading.current_thread().name)
            except Exception:  # noqa: BLE001
                log.exception("claim failed")
                job = None
            if job is None:
                self.stop.wait(1.0)
                continue
            process_job(self.ctx, job)

    def _housekeeping(self) -> None:
        from ..inbox.watcher import poll_once
        from .retention import run_retention

        last_retention = 0.0
        while not self.stop.is_set():
            try:
                poll_once(self.ctx)
            except Exception:  # noqa: BLE001 - e.g. Drive temporarily unreachable
                log.exception("inbox poll failed")
            if time.time() - last_retention > 24 * 3600:
                try:
                    run_retention(self.ctx)
                except Exception:  # noqa: BLE001
                    log.exception("retention failed")
                last_retention = time.time()
            self.stop.wait(self.ctx.settings.inbox_poll_seconds)
