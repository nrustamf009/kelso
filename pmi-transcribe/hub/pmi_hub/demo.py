"""`make demo`: a hub filled with DEMO talks in every state, so volunteers can try the whole flow on a phone.

Uses the fake ASR/LLM and local storage (no models, no Google). All content is the bundled synthetic fixture.
"""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from sqlmodel import select

from .context import Context
from .db.engine import db_session
from .db.models import Quote, Status, TalkSession
from .pipeline.steps import run_step
from .sessions import attach_source, create_session, set_status, to_utc

log = logging.getLogger(__name__)
FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
FIXTURE = FIXTURES / "talk_two_voices.m4a"

# (room, local start "HH:MM" on the first event day or None for unscheduled, approve?, failure to show)
PLAN: list[tuple[str, str | None, bool, str | None]] = [
    ("A", "09:00", False, None),     # ready for review
    ("A", "10:00", True, None),      # approved and published
    ("B", "10:00", False, None),     # no publishing consent -> Private only
    ("D", "13:00", False, "Ollama is not running on the hub (DEMO failure: press Retry)"),
    ("C", "10:00", False, None),     # no recording consent -> archived only
    ("B", None, False, None),        # recorded outside the schedule
]


def seed(ctx: Context) -> list[int]:
    """Create the DEMO sessions once. Returns their ids (empty if the hub already has sessions)."""
    with db_session(ctx.db) as db:
        if db.exec(select(TalkSession).limit(1)).first() is not None:
            return []
    tmp = ctx.settings.data_dir / "demo_src"
    tmp.mkdir(parents=True, exist_ok=True)
    src = tmp / "demo.m4a"
    shutil.copyfile(FIXTURE, src)
    for side in (".asr.json", ".diar.json"):
        shutil.copyfile(FIXTURE.with_suffix(side), src.with_suffix(side))
    ids = []
    day = min(e.start for e in ctx.event.schedule).date() if ctx.event.schedule else None
    for room, hhmm, approve, failure in PLAN:
        entry = None
        if hhmm and day:
            entry = next((e for e in ctx.event.schedule if e.room == room and e.start.date() == day
                          and e.start.strftime("%H:%M") == hhmm), None)
            if entry is None:
                continue
        override = None if entry else {"recording": True, "ai_processing": False, "publish_quotes": False,
                                       "publish_full": False}
        s = create_session(ctx, room_id=room, entry=entry, source="demo", source_ref="demo.m4a",
                           title=None if entry else "Recording without a talk (DEMO)", consent_override=override,
                           status=Status.UPLOADED)
        if entry is None and day:
            from datetime import datetime, time

            from .sessions import update_session

            when = datetime.combine(day, time(12, 5), tzinfo=ctx.event.tz)
            update_session(ctx, s.id, scheduled_start=to_utc(when))
        attach_source(ctx, s.id, src)
        step: str | None = "normalize"
        while step:
            if failure and step == "summarize":
                set_status(ctx, s.id, Status.FAILED, failed_step=step, error=failure)
                break
            step = run_step(ctx, s.id, step)
        if approve:
            _approve(ctx, s.id)
        ids.append(s.id)
    shutil.rmtree(tmp, ignore_errors=True)
    return ids


def _approve(ctx: Context, session_id: int) -> None:
    from .pipeline.steps import publish_approved

    with db_session(ctx.db) as db:
        for q in db.exec(select(Quote).where(Quote.session_id == session_id, Quote.check == "verified")):
            q.review, q.reviewed_by = "approved", "editor@example.org"
            db.add(q)
        db.commit()
    publish_approved(ctx, session_id, "editor@example.org")
