"""Chunked, idempotent uploads from room devices.

PUT  /api/recordings/{id}                 create (client-generated UUID; repeating the call is harmless)
PUT  /api/recordings/{id}/chunks/{seq}    raw bytes + X-Chunk-Sha256; same bytes again -> 200, different -> 409
POST /api/recordings/{id}/finalize        {"chunk_count": n}; missing chunks -> 409 with the list

All recordings of one session (e.g. the app restarted mid-talk) are joined in start order when the last one
is finalized.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlmodel import select

from ..context import Context, get_context
from ..db.engine import audit, db_session
from ..db.models import Chunk, Device, Recording, Status, TalkSession, utcnow
from ..pipeline import audio
from ..sessions import create_session, set_status
from .devices import current_device

router = APIRouter(prefix="/api/recordings")
_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
MIME_EXT = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/aac": ".aac",
            "audio/mpeg": ".mp3", "audio/mp3": ".mp3", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav",
            "audio/x-m4a": ".m4a", "audio/3gpp": ".3gp", "audio/amr": ".amr", "audio/flac": ".flac",
            "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm", "video/3gpp": ".3gp"}


class RecordingIn(BaseModel):
    schedule_key: str | None = Field(default=None, max_length=120)
    started_at: datetime | None = None
    mime: str = Field(default="audio/mp4", max_length=60)
    kind: str = Field(default="segments", pattern="^(segments|stream)$")
    group_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9-]{8,64}$")


def _check_id(rid: str) -> None:
    if not _ID.match(rid):
        raise HTTPException(400, "recording id must be a UUID-like string")


def _own(rec: Recording | None, dev: Device) -> Recording:
    if rec is None:
        raise HTTPException(404, "unknown recording: create it first")
    if rec.room_id != dev.room_id or rec.device_id != dev.id:
        raise HTTPException(403, "recording belongs to another device")
    return rec


def _session_for(ctx: Context, dev: Device, body: RecordingIn) -> int:
    entry = None
    if body.schedule_key:
        entry = next((e for e in ctx.event.schedule if e.key == body.schedule_key and e.room == dev.room_id), None)
        if entry is None:
            raise HTTPException(400, "unknown schedule entry for this room")
    if entry is not None and not entry.consent.recording and ctx.event.no_recording_consent == "block":
        raise HTTPException(403, "The speaker has not consented to recording. Recording is blocked for this talk.")
    with db_session(ctx.db) as db:
        if body.group_id:  # the next part of a talk whose recording stopped (screen lock, call, app restart)
            prev = db.exec(select(Recording).where(Recording.device_id == dev.id,
                                                   Recording.group_id == body.group_id,
                                                   Recording.session_id.is_not(None))).first()  # type: ignore[union-attr]
            if prev is not None:
                return int(prev.session_id)  # type: ignore[arg-type]
        elif entry is not None:  # clients without groups: reuse the open session of the same talk (app restarted)
            open_s = db.exec(select(TalkSession).where(TalkSession.room_id == dev.room_id,
                                                       TalkSession.schedule_key == entry.key,
                                                       TalkSession.status == Status.RECORDING)).first()
            if open_s:
                return int(open_s.id)  # type: ignore[arg-type]
    s = create_session(ctx, room_id=dev.room_id, entry=entry, source="upload", source_ref=f"device:{dev.id}")
    return int(s.id)  # type: ignore[arg-type]


@router.put("/{rid}")
def create_recording(rid: str, body: RecordingIn, response: Response, dev: Device = Depends(current_device)):
    _check_id(rid)
    ctx = get_context()
    with db_session(ctx.db) as db:
        rec = db.get(Recording, rid)
        if rec is not None:
            _own(rec, dev)
            response.status_code = 200
            return {"id": rid, "session_id": rec.session_id, "created": False}
    session_id = _session_for(ctx, dev, body)
    with db_session(ctx.db) as db:
        rec = Recording(id=rid, device_id=dev.id, room_id=dev.room_id, session_id=session_id, mime=body.mime,
                        kind=body.kind, group_id=body.group_id, started_at=body.started_at or utcnow())
        db.add(rec)
        db.commit()
    audit(f"device:{dev.id}", "recording.created", session_id=session_id, object_type="recording", object_id=rid,
          engine=ctx.db)
    response.status_code = 201
    return {"id": rid, "session_id": session_id, "created": True}


@router.put("/{rid}/chunks/{seq}")
async def put_chunk(rid: str, seq: int, request: Request, response: Response,
                    dev: Device = Depends(current_device)):
    _check_id(rid)
    if seq < 0 or seq > 100_000:
        raise HTTPException(400, "bad sequence number")
    ctx = get_context()
    expected = (request.headers.get("x-chunk-sha256") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise HTTPException(400, "X-Chunk-Sha256 header (hex) required")
    if int(request.headers.get("content-length") or 0) > ctx.settings.max_chunk_bytes:
        raise HTTPException(413, "chunk too large")
    with db_session(ctx.db) as db:
        rec = _own(db.get(Recording, rid), dev)
        if rec.finalized_at is not None:
            existing = db.exec(select(Chunk).where(Chunk.recording_id == rid, Chunk.seq == seq)).first()
            if existing and existing.sha256 == expected:
                return {"seq": seq, "stored": False}
            raise HTTPException(409, "recording already finalized")
        existing = db.exec(select(Chunk).where(Chunk.recording_id == rid, Chunk.seq == seq)).first()
    if existing is not None:
        if existing.sha256 == expected:
            response.status_code = 200
            return {"seq": seq, "stored": False}
        raise HTTPException(409, "a different chunk with this number already exists")
    data = await request.body()
    if len(data) > ctx.settings.max_chunk_bytes:
        raise HTTPException(413, "chunk too large")
    if hashlib.sha256(data).hexdigest() != expected:
        raise HTTPException(422, "sha256 mismatch: chunk corrupted in transit, retry")
    ext = MIME_EXT.get(rec.mime.split(";")[0].strip(), ".bin")
    folder = ctx.settings.data_dir / "recordings" / rid
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{seq:06d}{ext}"
    tmp = path.with_suffix(".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    with db_session(ctx.db) as db:
        if db.exec(select(Chunk).where(Chunk.recording_id == rid, Chunk.seq == seq)).first() is None:
            db.add(Chunk(recording_id=rid, seq=seq, sha256=expected, size=len(data), path=str(path)))
            db.commit()
    response.status_code = 201
    return {"seq": seq, "stored": True}


class FinalizeIn(BaseModel):
    chunk_count: int = Field(ge=1, le=100_000)


@router.post("/{rid}/finalize")
def finalize(rid: str, body: FinalizeIn, dev: Device = Depends(current_device)):
    _check_id(rid)
    ctx = get_context()
    from ..jobs.queue import enqueue

    with db_session(ctx.db) as db:
        rec = _own(db.get(Recording, rid), dev)
        if rec.finalized_at is not None:
            return {"id": rid, "finalized": True, "session_id": rec.session_id}
        have = {c.seq for c in db.exec(select(Chunk).where(Chunk.recording_id == rid))}
        missing = [i for i in range(body.chunk_count) if i not in have]
        if missing:
            raise HTTPException(409, {"missing": missing[:500]})
        rec.expected_chunks = body.chunk_count
        rec.finalized_at = utcnow()
        db.add(rec)
        db.commit()
        open_recs = db.exec(select(Recording).where(Recording.session_id == rec.session_id,
                                                    Recording.finalized_at.is_(None))).all()  # type: ignore[union-attr]
    audit(f"device:{dev.id}", "recording.finalized", session_id=rec.session_id, object_type="recording",
          object_id=rid, details={"chunks": body.chunk_count}, engine=ctx.db)
    if not open_recs and rec.session_id is not None:
        set_status(ctx, rec.session_id, Status.UPLOADED)
        enqueue(ctx, "assemble", session_id=rec.session_id, recording_id=rid)
    return {"id": rid, "finalized": True, "session_id": rec.session_id}


def assemble_recording(ctx: Context, rid: str) -> int | None:
    """Join chunks (and all finalized recordings of the same session) into the session's source file."""
    with db_session(ctx.db) as db:
        rec = db.get(Recording, rid)
        if rec is None or rec.session_id is None:
            return None
        recs = list(db.exec(select(Recording).where(Recording.session_id == rec.session_id,
                                                    Recording.finalized_at.is_not(None))  # type: ignore[union-attr]
                            .order_by(Recording.started_at)))
        chunk_paths = {r.id: [Path(c.path) for c in db.exec(select(Chunk).where(Chunk.recording_id == r.id)
                                                             .order_by(Chunk.seq))] for r in recs}
    ws = ctx.workspace(rec.session_id)
    parts: list[Path] = []
    for r in recs:
        ext = MIME_EXT.get(r.mime.split(";")[0].strip(), ".bin") if r.kind == "stream" else ".wav"
        out = ws / f"part-{r.id}{ext}"
        audio.assemble_chunks(chunk_paths[r.id], r.kind, out)
        parts.append(out)
    for old in ws.glob("source.*"):
        old.unlink()
    if len(parts) == 1:
        parts[0].rename(ws / f"source{parts[0].suffix}")
    else:
        lst = ws / "parts.txt"
        lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts))
        wavs = []
        for p in parts:  # decode each part to PCM first: parts may differ in codec
            w = p.with_suffix(".pcm.wav")
            subprocess.run([audio.require_ffmpeg(), "-y", "-loglevel", "error", "-i", str(p), "-ac", "1", "-ar",
                            "48000", "-c:a", "pcm_s16le", str(w)], check=True)
            wavs.append(w)
        lst.write_text("".join(f"file '{w.resolve().as_posix()}'\n" for w in wavs))
        subprocess.run([audio.require_ffmpeg(), "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i",
                        str(lst), "-c", "copy", str(ws / "source.wav")], check=True)
        for p in parts + wavs + [lst]:
            p.unlink(missing_ok=True)
    # sidecars for the fake engine (tests/demo only), uploaded as chunk metadata are not supported: copy if present
    for side in ("source.asr.json", "source.diar.json"):
        cand = ctx.settings.data_dir / "recordings" / rid / side
        if cand.exists():
            shutil.copyfile(cand, ws / side)
    return rec.session_id
