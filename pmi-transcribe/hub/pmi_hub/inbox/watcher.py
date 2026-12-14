"""Drive Inbox watcher: files dropped into `Inbox/<Room>` become sessions.

download -> hash check (the same file twice never makes a second session) -> create session matched to the
schedule by room + time -> enqueue processing -> move the file to `Inbox/_processed`.

Session time: a timestamp in the file name (`2027-03-12_1005_anything.m4a`, the recorder's default) or the
file's creation time minus its duration. Unmatched files become "Unscheduled recording" sessions without
consent (Private only, no AI) until an admin assigns them.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from pathlib import Path

from sqlmodel import select

from ..context import Context
from ..db.engine import audit, db_session
from ..db.models import InboxFile, Status
from ..pipeline.audio import probe_duration, sha256_file
from ..sessions import attach_source, create_session, time_from_filename

log = logging.getLogger(__name__)
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".ogg", ".opus", ".webm", ".flac", ".mp4", ".mov", ".3gp", ".amr", ".wma"}


def cache_path(ctx: Context, item_id: str, name: str) -> Path:
    """Where a downloaded Inbox file is kept until it is attached to its session."""
    safe = re.sub(r"[^A-Za-z0-9]+", "_", item_id).strip("_")[-80:]
    return ctx.settings.data_dir / "inbox_cache" / f"{safe}{Path(name).suffix.lower()}"


def _known(ctx: Context, *, storage_id: str = "", md5: str = "", sha256: str = "") -> InboxFile | None:
    with db_session(ctx.db) as db:
        if storage_id:
            hit = db.exec(select(InboxFile).where(InboxFile.storage_file_id == storage_id)).first()
            if hit:
                return hit
        if md5:
            hit = db.exec(select(InboxFile).where(InboxFile.md5 == md5, InboxFile.status == "processed")).first()
            if hit:
                return hit
        if sha256:
            return db.exec(select(InboxFile).where(InboxFile.sha256 == sha256,
                                                   InboxFile.status == "processed")).first()
    return None


def poll_once(ctx: Context) -> list[int]:
    from ..jobs.queue import enqueue

    storage = ctx.storage()
    created: list[int] = []
    cache = ctx.settings.data_dir / "inbox_cache"
    cache.mkdir(parents=True, exist_ok=True)
    for room in ctx.event.rooms:
        for item in storage.list_inbox(room.name):
            if item.name.startswith(".") or not any(item.name.lower().endswith(e) for e in AUDIO_EXT):
                continue
            prior = _known(ctx, storage_id=item.id) or (_known(ctx, md5=item.md5) if item.md5 else None)
            if prior:
                _record(ctx, item, room.id, status="duplicate", session_id=prior.session_id)
                storage.mark_processed(item.id)
                audit("inbox", "inbox.duplicate", session_id=prior.session_id, object_type="drive_file",
                      object_id=item.id, engine=ctx.db)
                continue
            local = cache_path(ctx, item.id, item.name)
            storage.download(item.id, local)
            digest = sha256_file(local)
            prior = _known(ctx, sha256=digest)
            if prior:
                local.unlink(missing_ok=True)
                _record(ctx, item, room.id, status="duplicate", session_id=prior.session_id, sha256=digest)
                storage.mark_processed(item.id)
                continue
            when = time_from_filename(item.name, ctx.event.tz)
            if when is None and item.created is not None:
                when = item.created - timedelta(seconds=probe_duration(local))
            entry = ctx.event.find_session(room.id, when) if when else None
            s = create_session(ctx, room_id=room.id, entry=entry, source="inbox", source_ref=item.name,
                               status=Status.UPLOADED)
            attach_source(ctx, s.id, local, move=True)
            _record(ctx, item, room.id, status="processed", session_id=s.id, sha256=digest)
            storage.mark_processed(item.id)
            audit("inbox", "session.created", session_id=s.id, object_type="drive_file", object_id=item.id,
                  details={"room": room.id, "scheduled": bool(entry), "sha256": digest}, engine=ctx.db)
            enqueue(ctx, "normalize", session_id=s.id)
            created.append(s.id)
            log.info("inbox: %s -> session %s (%s)", item.name, s.id, "scheduled" if entry else "unscheduled")
    return created


def _record(ctx: Context, item, room_id: str, *, status: str, session_id: int | None, sha256: str = "") -> None:
    with db_session(ctx.db) as db:
        db.add(InboxFile(storage_file_id=item.id, room_id=room_id, name=item.name, md5=item.md5, sha256=sha256,
                         size=item.size, session_id=session_id, status=status))
        db.commit()
