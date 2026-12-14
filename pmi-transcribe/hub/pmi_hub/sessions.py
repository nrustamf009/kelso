"""Creating sessions (talks) and attaching source audio."""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

from .config import ScheduleEntry
from .context import Context
from .db.engine import db_session
from .db.models import Status, TalkSession, utcnow

_FNAME_TS = re.compile(r"(?P<d>20\d\d-?\d\d-?\d\d)[ _T-]?(?P<h>\d\d)[:\-h.]?(?P<m>\d\d)")


def to_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


def as_aware_utc(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=UTC) if dt is not None and dt.tzinfo is None else dt


def time_from_filename(name: str, tz) -> datetime | None:
    m = _FNAME_TS.search(name)
    if not m:
        return None
    d = m.group("d").replace("-", "")
    try:
        return datetime.strptime(f"{d}{m.group('h')}{m.group('m')}", "%Y%m%d%H%M").replace(tzinfo=tz)
    except ValueError:
        return None


def create_session(
    ctx: Context,
    *,
    room_id: str,
    entry: ScheduleEntry | None,
    source: str,
    source_ref: str = "",
    title: str | None = None,
    speakers: list[str] | None = None,
    consent_override: dict[str, bool] | None = None,
    status: str = Status.RECORDING,
) -> TalkSession:
    room = ctx.event.room(room_id)
    if entry is not None:
        spk = [{"name": s.name, "company": s.company} for s in entry.speakers]
        consent = {"recording": entry.consent.recording, "ai_processing": entry.consent.ai_processing,
                   "publish_quotes": entry.consent.publish_quotes, "publish_full": entry.consent.publish_full}
    else:
        spk = []
        # Unscheduled recordings get no consent until an admin records it (safe default).
        consent = {"recording": False, "ai_processing": False, "publish_quotes": False, "publish_full": False}
    if speakers is not None:
        spk = [{"name": n, "company": ""} for n in speakers]
    if consent_override:
        consent.update(consent_override)
    s = TalkSession(
        room_id=room.id,
        schedule_key=entry.key if entry else "",
        title=title if title is not None else (entry.title if entry else "Unscheduled recording"),
        speakers_json=json.dumps(spk),
        scheduled_start=to_utc(entry.start) if entry else None,
        scheduled_end=to_utc(entry.end) if entry else None,
        consent_recording=consent["recording"],
        consent_ai_processing=consent["ai_processing"],
        consent_publish_quotes=consent["publish_quotes"],
        consent_publish_full=consent["publish_full"],
        diarization=entry.diarization if entry else "auto",
        status=status,
        source=source,
        source_ref=source_ref,
    )
    with db_session(ctx.db) as db:
        db.add(s)
        db.commit()
        db.refresh(s)
    return s


def attach_source(ctx: Context, session_id: int, src: Path, *, move: bool = False) -> Path:
    """Copy the original recording into the session workspace as `source.<ext>` (+ test sidecars)."""
    ws = ctx.workspace(session_id)
    for old in ws.glob("source.*"):
        old.unlink()
    dst = ws / f"source{src.suffix.lower() or '.bin'}"
    (shutil.move if move else shutil.copyfile)(src, dst)
    for side in (".asr.json", ".diar.json"):  # fake-engine sidecars (tests / demo only)
        cand = src.with_suffix(side) if src.with_suffix(side).exists() else Path(str(src) + side)
        if cand.exists():
            shutil.copyfile(cand, ws / f"source{side}")
    return dst


def speaker_names(s: TalkSession) -> list[str]:
    return [sp["name"] for sp in s.speakers if sp.get("name")]


def speaker_terms(s: TalkSession) -> list[str]:
    out = []
    for sp in s.speakers:
        out.append(sp.get("name", ""))
        if sp.get("company"):
            out.append(sp["company"])
    return [t for t in out if t]


def set_status(ctx: Context, session_id: int, status: str, *, failed_step: str | None = None,
               error: str | None = None) -> TalkSession:
    with db_session(ctx.db) as db:
        s = db.get(TalkSession, session_id)
        assert s is not None
        s.status = status
        s.failed_step = failed_step
        s.error = error
        s.updated_at = utcnow()
        db.add(s)
        db.commit()
        db.refresh(s)
        return s


def get_session(ctx: Context, session_id: int) -> TalkSession:
    with db_session(ctx.db) as db:
        s = db.get(TalkSession, session_id)
        if s is None:
            raise KeyError(session_id)
        return s


def update_session(ctx: Context, session_id: int, **fields) -> TalkSession:
    with db_session(ctx.db) as db:
        s = db.get(TalkSession, session_id)
        assert s is not None
        for k, v in fields.items():
            setattr(s, k, v)
        s.updated_at = utcnow()
        db.add(s)
        db.commit()
        db.refresh(s)
        return s
