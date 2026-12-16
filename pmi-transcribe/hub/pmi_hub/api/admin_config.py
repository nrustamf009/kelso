"""Admin pages to run the event from a phone: schedule + consent, rooms, people."""

from __future__ import annotations

import json
import re
from dataclasses import asdict

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlmodel import select

from .. import config_edit as ce
from ..config import Consent, ScheduleEntry
from ..context import get_context
from ..db.engine import audit, db_session
from ..db.models import Person, Status, TalkSession
from ..jobs.queue import enqueue
from ..sessions import to_utc, update_session
from .auth import User, require
from .web import _render, _rerun_after_consent

router = APIRouter()
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _consent(e: ScheduleEntry | None) -> dict[str, bool]:
    c = e.consent if e else Consent()
    return asdict(c)


def _sessions_for(key: str) -> list[TalkSession]:
    with db_session(get_context().db) as db:
        return list(db.exec(select(TalkSession).where(TalkSession.schedule_key == key)))


@router.get("/admin/schedule", response_class=HTMLResponse)
def schedule_page(request: Request, user: User = require("admin")):
    ev = get_context().event
    days: dict[str, list[ScheduleEntry]] = {}
    for e in sorted(ev.schedule, key=lambda x: (x.start, x.room)):
        days.setdefault(e.start.strftime("%A %Y-%m-%d"), []).append(e)
    return _render(request, "schedule.html", user, days=days)


def _form_values(e: ScheduleEntry | None, default_room: str, default_day: str) -> dict[str, object]:
    if e is None:
        return {"room": default_room, "day": default_day, "start": "", "end": "", "title": "", "speakers": "",
                "recording": False, "ai_processing": False, "publish_quotes": False, "publish_full": False,
                "diarization": "auto", "note": ""}
    return {"room": e.room, "day": e.start.strftime("%Y-%m-%d"), "start": e.start.strftime("%H:%M"),
            "end": e.end.strftime("%H:%M"), "title": e.title, "speakers": "\n".join(s.label() for s in e.speakers),
            **_consent(e), "diarization": e.diarization, "note": ""}


def _edit_page(request: Request, user: User, key: str, f: dict[str, object], error: str = "") -> HTMLResponse:
    entry = next((e for e in get_context().event.schedule if e.key == key), None) if key else None
    resp = _render(request, "schedule_edit.html", user, entry=entry, key=key, f=f, error=error,
                   sessions=_sessions_for(key) if key else [])
    if error:
        resp.status_code = 400
    return resp


@router.get("/admin/schedule/edit", response_class=HTMLResponse)
def schedule_edit(request: Request, key: str = "", room: str = "", user: User = require("admin")):
    ev = get_context().event
    entry = next((e for e in ev.schedule if e.key == key), None) if key else None
    if key and entry is None:
        raise HTTPException(404, "talk not found (changed by someone else?)")
    last = max(ev.schedule, key=lambda e: e.start, default=None)
    f = _form_values(entry, room or (ev.rooms[0].id if ev.rooms else ""),
                     last.start.strftime("%Y-%m-%d") if last else "")
    return _edit_page(request, user, key, f)


@router.post("/admin/schedule/save", response_class=HTMLResponse)
def schedule_save(request: Request, original_key: str = Form(""), room: str = Form(...), day: str = Form(...),
                  start: str = Form(...), end: str = Form(...), title: str = Form(...), speakers: str = Form(""),
                  recording: str = Form(""), ai_processing: str = Form(""), publish_quotes: str = Form(""),
                  publish_full: str = Form(""), diarization: str = Form("auto"), note: str = Form(""),
                  user: User = require("admin")):
    ctx = get_context()
    ev = ctx.event
    before_entry = next((e for e in ev.schedule if e.key == original_key), None) if original_key else None
    consent = Consent(bool(recording), bool(ai_processing), bool(publish_quotes), bool(publish_full))
    before = _consent(before_entry)
    after = asdict(consent)
    form = ce.TalkForm(room, day, start, end, title, speakers, consent, diarization)
    submitted = {"room": room, "day": day, "start": start, "end": end, "title": title, "speakers": speakers,
                 **after, "diarization": diarization, "note": note}

    if after != before and any(after.values()) and not note.strip():
        return _edit_page(request, user, original_key, submitted,
                          "Consent changed: add a note saying where the signed form is.")
    try:
        new = ce.upsert_talk(ctx.settings.config_dir, ev, form, original_key or None)
    except ce.ConfigError as e:
        return _edit_page(request, user, original_key, submitted, str(e))
    ctx.reload_event()
    audit(user.email, "schedule.saved", object_type="talk", object_id=new.key,
          details={"before_key": original_key or None, "title": new.title, "consent_before": before,
                   "consent_after": after, "note": note[:200]}, engine=ctx.db)

    # sessions already recorded for this talk follow the schedule (times, title, speakers, consent)
    for s in _sessions_for(original_key) if original_key else []:
        s_before = {"consent_recording": s.consent_recording, "consent_ai_processing": s.consent_ai_processing,
                    "consent_publish_quotes": s.consent_publish_quotes, "consent_publish_full": s.consent_publish_full}
        s = update_session(ctx, s.id, schedule_key=new.key, title=new.title, room_id=new.room,
                           speakers_json=json.dumps([{"name": x.name, "company": x.company} for x in new.speakers]),
                           scheduled_start=to_utc(new.start), scheduled_end=to_utc(new.end),
                           consent_recording=consent.recording, consent_ai_processing=consent.ai_processing,
                           consent_publish_quotes=consent.publish_quotes, consent_publish_full=consent.publish_full)
        s_after = {f"consent_{k}": v for k, v in after.items()}
        if s_after != s_before:
            audit(user.email, "consent.changed", session_id=s.id,
                  details={"before": s_before, "after": s_after, "note": note[:200], "via": "schedule"},
                  engine=ctx.db)
            _rerun_after_consent(ctx, s, s_before)
        elif s.status == Status.DRAFT_IN_DOCS:
            enqueue(ctx, "publish_draft", session_id=s.id)  # new title/speakers in the draft docs
    return RedirectResponse("/admin/schedule?done=talk", status_code=303)


@router.post("/admin/schedule/delete")
def schedule_delete(key: str = Form(...), user: User = require("admin")):
    ctx = get_context()
    if _sessions_for(key):
        raise HTTPException(400, "This talk already has recordings: edit it instead of deleting.")
    try:
        gone = ce.delete_talk(ctx.settings.config_dir, ctx.event, key)
    except ce.ConfigError as e:
        raise HTTPException(400, str(e)) from e
    ctx.reload_event()
    audit(user.email, "schedule.deleted", object_type="talk", object_id=key, details={"title": gone.title},
          engine=ctx.db)
    return RedirectResponse("/admin/schedule?done=talk_deleted", status_code=303)


@router.post("/admin/rooms")
def room_save(room_id: str = Form(...), name: str = Form(...), user: User = require("admin")):
    ctx = get_context()
    try:
        r = ce.upsert_room(ctx.settings.config_dir, ctx.event, room_id, name)
    except ce.ConfigError as e:
        raise HTTPException(400, str(e)) from e
    ctx.reload_event()
    audit(user.email, "room.saved", object_type="room", object_id=r.id, details={"name": r.name}, engine=ctx.db)
    return RedirectResponse("/admin/rooms?done=room", status_code=303)


@router.post("/admin/people")
def people_add(email: str = Form(...), role: str = Form("editor"), user: User = require("admin")):
    ctx = get_context()
    e = email.strip().lower()
    if not EMAIL_RE.match(e) or role not in ("editor", "admin"):
        raise HTTPException(400, "Enter a Google account email and a role (editor or admin).")
    with db_session(ctx.db) as db:
        p = db.get(Person, e) or Person(email=e)
        p.role, p.added_by = role, user.email
        db.add(p)
        db.commit()
    audit(user.email, "person.saved", object_type="person", object_id=e, details={"role": role}, engine=ctx.db)
    return RedirectResponse("/admin/people?done=person", status_code=303)


@router.post("/admin/people/remove")
def people_remove(email: str = Form(...), user: User = require("admin")):
    ctx = get_context()
    e = email.strip().lower()
    if e == user.email.lower():
        raise HTTPException(400, "You cannot remove yourself.")
    with db_session(ctx.db) as db:
        p = db.get(Person, e)
        if p is not None:
            db.delete(p)
            db.commit()
    audit(user.email, "person.removed", object_type="person", object_id=e, engine=ctx.db)
    return RedirectResponse("/admin/people?done=person_removed", status_code=303)


def people(ctx_settings) -> list[dict[str, str]]:
    out = [{"email": e, "role": "admin", "source": ".env"} for e in sorted(ctx_settings.admins)]
    with db_session(get_context().db) as db:
        rows = list(db.exec(select(Person).order_by(Person.email)))
    seen = {p["email"] for p in out}
    out += [{"email": p.email, "role": p.role, "source": "admin page"} for p in rows if p.email not in seen]
    seen |= {p.email for p in rows}
    out += [{"email": e, "role": "editor", "source": ".env"} for e in sorted(ctx_settings.editors) if e not in seen]
    return out


# --- admin pages (one screen each, phone first) ---------------------------------------------------
def _health(ctx):
    from ..health import run_checks

    return run_checks(ctx.settings, ctx.hw)


@router.get("/admin", response_class=HTMLResponse)
def admin_home(request: Request, user: User = require("admin")):
    from ..db.engine import verify_audit_chain
    from .devices import devices_by_room

    ctx = get_context()
    devs = devices_by_room(ctx)
    checks = _health(ctx)
    return _render(request, "admin.html", user, n_rooms=len(ctx.event.rooms),
                   n_phones=sum(len(v) for v in devs.values()), n_talks=len(ctx.event.schedule),
                   n_people=len(people(ctx.settings)), problems=[c for c in checks if c.level in ("bad", "warn")],
                   chain_ok=verify_audit_chain(ctx.db))


@router.get("/admin/rooms", response_class=HTMLResponse)
def admin_rooms(request: Request, user: User = require("admin")):
    from .devices import devices_by_room

    ctx = get_context()
    return _render(request, "admin_rooms.html", user, devices=devices_by_room(ctx),
                   https=ctx.settings.base_url.startswith("https://"), base_url=ctx.settings.base_url)


@router.get("/admin/pair/status", response_class=HTMLResponse)
def pair_status(request: Request, room: str, since: str, user: User = require("admin")):
    """Polled while a pairing code is shown: tells the admin when the phone has paired."""
    from datetime import datetime

    from ..db.models import Device, aware

    ctx = get_context()
    t0 = datetime.fromisoformat(since)
    with db_session(ctx.db) as db:
        devs = [d for d in db.exec(select(Device).where(Device.room_id == room, Device.revoked_at.is_(None)))  # type: ignore[union-attr]
                if aware(d.created_at) >= t0]
    # 286 tells htmx to stop polling
    if devs:
        from .icons import icon

        return HTMLResponse(f'<p class="paired" role="status">{icon("check", 18)} Paired: {_esc(devs[-1].name)}. '
                            'It can record now.</p>', status_code=286)
    from ..db.models import utcnow
    from .devices import PAIRING_TTL

    if utcnow() > aware(t0) + PAIRING_TTL:
        return HTMLResponse('<p class="small warn">The code expired. Tap Pair a phone again.</p>', status_code=286)
    return HTMLResponse('<p class="wait"><span class="spinner"></span> Waiting for the phone…</p>')


def _esc(text: str) -> str:
    import html

    return html.escape(text or "phone")


@router.get("/admin/people", response_class=HTMLResponse)
def admin_people(request: Request, user: User = require("admin")):
    return _render(request, "admin_people.html", user, people=people(get_context().settings))


@router.get("/admin/hub", response_class=HTMLResponse)
def admin_hub(request: Request, user: User = require("admin")):
    ctx = get_context()
    from ..jobs.queue import queue_counts

    return _render(request, "admin_hub.html", user, checks=_health(ctx), settings=ctx.settings,
                   queue=queue_counts(ctx))


@router.get("/admin/audit", response_class=HTMLResponse)
def admin_audit(request: Request, user: User = require("admin")):
    from ..db.engine import verify_audit_chain
    from ..db.models import AuditLog

    ctx = get_context()
    with db_session(ctx.db) as db:
        log = list(db.exec(select(AuditLog).order_by(AuditLog.id.desc()).limit(300)))  # type: ignore[union-attr]
    return _render(request, "admin_audit.html", user, log=log, chain_ok=verify_audit_chain(ctx.db))
