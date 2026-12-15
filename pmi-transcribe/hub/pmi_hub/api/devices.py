"""Room devices: QR pairing, write-only bearer tokens bound to one room, heartbeat, own-room program.

A token can only: create recordings in its room, upload chunks, finalize, send heartbeats and read the public
program of its own room. It cannot read transcripts, documents or anything of other rooms.
"""

from __future__ import annotations

import hashlib
import io
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import select

from ..context import Context, get_context
from ..db.engine import audit, db_session
from ..db.models import Device, PairingCode, aware, utcnow

router = APIRouter(prefix="/api")
PAIRING_TTL = timedelta(minutes=10)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def new_pairing_code(ctx: Context, room_id: str, created_by: str) -> str:
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    with db_session(ctx.db) as db:
        db.add(PairingCode(code_hash=_hash(code), room_id=room_id, created_by=created_by,
                           expires_at=utcnow() + PAIRING_TTL))
        db.commit()
    audit(created_by, "device.pairing_code", object_type="room", object_id=room_id, engine=ctx.db)
    return code


def pairing_payload(ctx: Context, code: str) -> str:
    """What the QR code contains: a link that opens the phone recorder; the app reads hub + code from it."""
    return f"{ctx.settings.base_url}/recorder?pair={code}"


def qr_svg(data: str) -> str:
    import qrcode
    import qrcode.image.svg

    img = qrcode.make(data, image_factory=qrcode.image.svg.SvgPathImage, box_size=12)
    buf = io.BytesIO()
    img.save(buf)
    return buf.getvalue().decode()


class PairIn(BaseModel):
    code: str = Field(min_length=6, max_length=16)
    device_name: str = Field(default="", max_length=80)


@router.post("/devices/pair")
def pair(body: PairIn):
    ctx = get_context()
    code = body.code.strip().upper().replace("-", "").replace(" ", "")
    with db_session(ctx.db) as db:
        pc = db.exec(select(PairingCode).where(PairingCode.code_hash == _hash(code))).first()
        if pc is None or pc.used_at is not None or aware(pc.expires_at) < utcnow():
            raise HTTPException(400, "Pairing code is invalid or expired. Ask an admin for a new QR code.")
        pc.used_at = utcnow()
        token = secrets.token_urlsafe(32)
        dev = Device(room_id=pc.room_id, name=body.device_name or "device", token_hash=_hash(token))
        db.add(pc)
        db.add(dev)
        db.commit()
        db.refresh(dev)
    room = ctx.event.room(dev.room_id)
    audit(f"device:{dev.id}", "device.paired", object_type="room", object_id=room.id,
          details={"name": dev.name}, engine=ctx.db)
    return {"token": token, "device_id": dev.id, "room_id": room.id, "room_name": room.name,
            "event": ctx.event.name}


def current_device(request: Request) -> Device:
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("bearer "):
        raise HTTPException(401, "device token required")
    ctx = get_context()
    with db_session(ctx.db) as db:
        dev = db.exec(select(Device).where(Device.token_hash == _hash(auth[7:].strip()))).first()
    if dev is None or dev.revoked_at is not None:
        raise HTTPException(401, "device token invalid or revoked: pair again")
    return dev


class HeartbeatIn(BaseModel):
    recording_id: str | None = None
    last_seq: int | None = None
    level_db: float | None = Field(default=None, ge=-160, le=20)
    battery: float | None = Field(default=None, ge=0, le=1)
    queue_len: int | None = Field(default=None, ge=0)
    is_recording: bool = False


@router.post("/device/heartbeat")
def heartbeat(body: HeartbeatIn, dev: Device = Depends(current_device)):
    ctx = get_context()
    with db_session(ctx.db) as db:
        d = db.get(Device, dev.id)
        assert d is not None
        d.last_seen_at = utcnow()
        d.last_level_db = body.level_db
        d.last_recording_id = body.recording_id
        d.last_seq = body.last_seq
        d.battery = body.battery
        d.queue_len = body.queue_len
        d.is_recording = body.is_recording
        db.add(d)
        db.commit()
    return {"ok": True, "server_time": utcnow().isoformat()}


@router.get("/device/me")
def device_me(dev: Device = Depends(current_device)):
    """Own room's public program only (titles, speakers, times, whether recording is allowed)."""
    ctx = get_context()
    room = ctx.event.room(dev.room_id)
    now = utcnow().astimezone(ctx.event.tz)
    current = ctx.event.find_session(room.id, now, slack_minutes=10)
    entries = []
    for e in ctx.event.schedule:
        if e.room != room.id:
            continue
        entries.append({
            "key": e.key, "title": e.title, "speakers": [s.name for s in e.speakers],
            "start": e.start.isoformat(), "end": e.end.isoformat(),
            "recording_allowed": e.consent.recording or ctx.event.no_recording_consent != "block",
            "consent_recording": e.consent.recording,
        })
    return {"device_id": dev.id, "room_id": room.id, "room_name": room.name, "event": ctx.event.name,
            "timezone": str(ctx.event.tz),
            "no_recording_consent": ctx.event.no_recording_consent,
            "current_key": current.key if current else None, "schedule": entries}


def revoke_device(ctx: Context, device_id: int, actor: str) -> None:
    with db_session(ctx.db) as db:
        d = db.get(Device, device_id)
        if d is None:
            raise HTTPException(404)
        d.revoked_at = utcnow()
        db.add(d)
        db.commit()
    audit(actor, "device.revoked", object_type="device", object_id=device_id, engine=ctx.db)


def devices_by_room(ctx: Context) -> dict[str, list[Device]]:
    out: dict[str, list[Device]] = {r.id: [] for r in ctx.event.rooms}
    with db_session(ctx.db) as db:
        for d in db.exec(select(Device).where(Device.revoked_at.is_(None))):  # type: ignore[union-attr]
            out.setdefault(d.room_id, []).append(d)
    return out
