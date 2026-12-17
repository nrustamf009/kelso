"""Web pages: room board (SSE), session card + editor, admin, phone recorder page, local Drive files."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from sqlalchemy import func
from sqlmodel import select

from ..context import Context, get_context
from ..db.engine import audit, db_session
from ..db.models import STEP_NAMES, AuditLog, Chunk, Job, Quote, Recording, Status, TalkSession, aware, utcnow
from ..jobs.queue import enqueue, queue_counts
from ..pipeline import steps as pl
from ..pipeline.export import label
from ..pipeline.merge import AUDIENCE, MODERATOR
from ..pipeline.transcript import Transcript
from ..sessions import as_aware_utc, get_session, speaker_names, update_session
from ..verify.quotes import TranscriptIndex, check_quote
from .auth import User, csrf_token, require
from .devices import devices_by_room, new_pairing_code, pairing_payload, qr_svg, revoke_device
from .templating import templates
from .ui import FILTERS, PROCESSING, STATUS_AFTER, flash_for, matches, review_checklist, status_view

router = APIRouter()
ONLINE_S = 30


def _render(request: Request, name: str, user: User | None, status_code: int = 200, **ctx_vars: Any) -> HTMLResponse:
    ctx = get_context()
    return templates.TemplateResponse(request, name, {
        "user": user, "csrf": csrf_token(request), "event": ctx.event, "nav_todo": nav_todo(ctx) if user else 0,
        "flash": flash_for(request.query_params.get("done")), **ctx_vars}, status_code=status_code)


def nav_todo(ctx: Context) -> int:
    """Talks waiting for a person: ready for review (publishable) or failed."""
    with db_session(ctx.db) as db:
        rows = db.exec(select(TalkSession).where(TalkSession.status.in_([Status.DRAFT_IN_DOCS, Status.FAILED])))  # type: ignore[attr-defined]
        return sum(1 for s in rows if s.status == Status.FAILED or s.can_publish)


# --- board ---------------------------------------------------------------------------------------
def board_data(ctx: Context) -> dict[str, Any]:
    now = utcnow()
    devs = devices_by_room(ctx)
    rooms = []
    with db_session(ctx.db) as db:
        sessions = list(db.exec(select(TalkSession).order_by(TalkSession.scheduled_start, TalkSession.id)))
        last_chunk = dict(db.exec(select(Recording.room_id, func.max(Chunk.received_at))
                                  .join(Chunk, Chunk.recording_id == Recording.id)
                                  .group_by(Recording.room_id)).all())
    for r in ctx.event.rooms:
        current = ctx.event.find_session(r.id, now.astimezone(ctx.event.tz), slack_minutes=10)
        upcoming = [e for e in ctx.event.schedule if e.room == r.id and e.start > now]
        dlist = []
        for d in devs.get(r.id, []):
            online = d.last_seen_at is not None and (now - aware(d.last_seen_at)).total_seconds() < ONLINE_S
            dlist.append({"d": d, "online": online})
        rooms.append({
            "room": r, "current": current, "next": upcoming[0] if upcoming else None, "devices": dlist,
            "recording": any(x["online"] and x["d"].is_recording for x in dlist),
            "online": any(x["online"] for x in dlist),
            "last_chunk": last_chunk.get(r.id),
            "sessions": [s for s in sessions if s.room_id == r.id][-4:][::-1],
        })
    counts = {k: sum(1 for s in sessions if matches(s, k)) for k, _ in FILTERS if k}
    queue = queue_counts(ctx)
    return {"rooms": rooms, "queue": queue, "busy": sum(queue.values()), "now": now, "counts": counts,
            "inbox": inbox(ctx, sessions), "in_progress": in_progress(sessions), "total": len(sessions)}


def _speakers(s: TalkSession) -> str:
    names = [x["name"] for x in json.loads(s.speakers_json or "[]") if x.get("name")]
    return ", ".join(names)


def inbox(ctx: Context, sessions: list[TalkSession]) -> list[dict[str, Any]]:
    """Each talk that waits for a person, with exactly what is left to do (Home page)."""
    review = [s for s in sessions if matches(s, "review")]
    pending: dict[int, int] = {}
    actions: dict[int, set[str]] = {}
    if review:
        ids = [s.id for s in review]
        with db_session(ctx.db) as db:
            for sid, n in db.exec(select(Quote.session_id, func.count()).where(  # type: ignore[call-overload]
                    Quote.session_id.in_(ids), Quote.review == "pending").group_by(Quote.session_id)):  # type: ignore[union-attr]
                pending[sid] = n
            for sid, act in db.exec(select(AuditLog.session_id, AuditLog.action).where(
                    AuditLog.session_id.in_(ids)).distinct()):  # type: ignore[union-attr]
                actions.setdefault(sid, set()).add(act)
    items: list[dict[str, Any]] = []
    names = {r.id: r.name for r in ctx.event.rooms}
    for s in sessions:
        where = " · ".join(x for x in (names.get(s.room_id, s.room_id),
                                        as_aware_utc(s.scheduled_start or s.created_at)
                                        .astimezone(ctx.event.tz).strftime("%a %H:%M"), _speakers(s)) if x)
        if s.status == Status.FAILED:
            step = status_view(s).hint.split(" failed")[0]
            items.append({"s": s, "kind": "failed", "where": where, "icon": "alert", "tone": "bad",
                          "what": f"{step} failed: {s.error}" if s.error else f"{step} failed",
                          "left": ["Nothing is lost: Try again repeats only this step"]})
        elif matches(s, "review"):
            ed = pl.read_json(ctx.workspace(s.id) / "editorial.json", {}) or {}
            todo = []
            if "speakers.mapped" not in actions.get(s.id, set()):
                todo.append("check who is speaking")
            if "summary" not in ed:
                todo.append("read the summary")
            if pending.get(s.id):
                n = pending[s.id]
                todo.append(f"approve or reject {n} quote{'s' if n != 1 else ''}")
            items.append({"s": s, "kind": "review", "where": where, "icon": "edit", "tone": "warn",
                          "what": "Draft is ready: about 10 minutes to check and publish",
                          "left": todo or ["all checks done: approve to publish"]})
        elif matches(s, "unscheduled"):
            items.append({"s": s, "kind": "unscheduled", "where": where, "icon": "calendar", "tone": "info",
                          "what": "Recorded outside the schedule, so nothing is processed or published",
                          "left": ["pick the talk it belongs to"], "admin_only": True})
    order = {"failed": 0, "review": 1, "unscheduled": 2}
    return sorted(items, key=lambda x: order[x["kind"]])


def in_progress(sessions: list[TalkSession]) -> list[dict[str, Any]]:
    out = []
    for s in sessions:
        if s.status in PROCESSING:
            i = STATUS_AFTER[s.status]
            out.append({"s": s, "step": i + 1, "of": len(STEP_NAMES), "hint": status_view(s).hint.split(".")[0]})
    return out


@router.get("/", response_class=HTMLResponse)
def board(request: Request, user: User = require("editor")):
    ctx = get_context()
    return _render(request, "board.html", user, **board_data(ctx), storage=ctx.settings.storage_backend)


@router.get("/partials/board", response_class=HTMLResponse)
def board_partial(request: Request, user: User = require("editor")):
    return _render(request, "_board_rooms.html", user, **board_data(get_context()))


@router.get("/events/board")
async def board_events(request: Request, user: User = require("editor")):
    ctx = get_context()
    tpl = templates.env.get_template("_board_rooms.html")

    async def stream():
        while not await request.is_disconnected():
            data = await asyncio.to_thread(board_data, ctx)
            html = tpl.render(**data, user=user, csrf=csrf_token(request), event=ctx.event)
            yield "event: board\n" + "".join(f"data: {line}\n" for line in html.splitlines()) + "\n"
            await asyncio.sleep(2)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/sessions", response_class=HTMLResponse)
def sessions_list(request: Request, room: str = "", show: str = "", status: str = "", user: User = require("editor")):
    ctx = get_context()
    with db_session(ctx.db) as db:
        q = select(TalkSession).order_by(TalkSession.scheduled_start.desc(), TalkSession.id.desc())  # type: ignore[union-attr]
        if room:
            q = q.where(TalkSession.room_id == room)
        if status:  # old links: ?status=FAILED
            show = show or {"FAILED": "failed", "DRAFT_IN_DOCS": "review", "APPROVED": "published"}.get(status, "")
        rows = list(db.exec(q.limit(1000)))
    counts = {k: sum(1 for s in rows if matches(s, k)) for k, _ in FILTERS}
    rows = [s for s in rows if matches(s, show)]
    return _render(request, "sessions.html", user, sessions=rows, room=room, show=show, filters=FILTERS,
                   counts=counts)


# --- session card / editor ---------------------------------------------------------------------
def session_view(ctx: Context, s: TalkSession) -> dict[str, Any]:
    ws = ctx.workspace(s.id)
    tr = Transcript.load(ws / "transcript.json") if (ws / "transcript.json").exists() else None
    llm = pl.read_json(ws / "llm.json", {}) or {}
    ed = pl.read_json(ws / "editorial.json", {}) or {}
    smap = s.speaker_map
    segments = []
    if tr:
        audience = {int(k): v for k, v in (llm.get("audience") or {}).items()}
        saved = {int(k): v for k, v in (ed.get("audience") or {}).items()}
        audience.update(saved)
        for i, seg in enumerate(tr.segments):
            segments.append({"i": i, "seg": seg, "who": label(seg.speaker, smap),
                             "paraphrase": audience.get(i, ""), "paraphrase_saved": i in saved})
    times: dict[str, float] = {}
    first: dict[str, float] = {}
    sample: dict[str, str] = {}
    for seg in tr.segments if tr else []:
        times[seg.speaker] = times.get(seg.speaker, 0) + seg.end - seg.start
        if seg.speaker not in first:
            first[seg.speaker], sample[seg.speaker] = seg.start, seg.text
    with db_session(ctx.db) as db:
        quotes = list(db.exec(select(Quote).where(Quote.session_id == s.id).order_by(Quote.start)))
        jobs = list(db.exec(select(Job).where(Job.session_id == s.id).order_by(Job.id.desc()).limit(10)))  # type: ignore[union-attr]
        log = list(db.exec(select(AuditLog).where(AuditLog.session_id == s.id).order_by(AuditLog.id.desc())  # type: ignore[union-attr]
                           .limit(30)))
        actions = set(db.exec(select(AuditLog.action).where(AuditLog.session_id == s.id).distinct()))
    reached = STEP_NAMES.index(s.failed_step) if s.failed_step in STEP_NAMES else None
    status_order = [st for _, st, _ in pl.STEPS]
    done_upto = status_order.index(s.status) if s.status in status_order else (-1 if reached is None else reached - 1)
    if s.status == Status.APPROVED:
        done_upto = len(status_order) - 1
    timeline = [{"step": n, "state": "done" if i <= done_upto else ("failed" if s.failed_step == n else
                 ("active" if i == done_upto + 1 and s.status in PROCESSING else "todo"))}
                for i, n in enumerate(STEP_NAMES)]
    view = {
        "s": s, "room": ctx.event.room(s.room_id), "tr": tr, "segments": segments, "quotes": quotes, "jobs": jobs,
        "log": log, "timeline": timeline, "llm": llm,
        "summary": ed.get("summary") or llm.get("summary") or [],
        "takeaways": ed.get("takeaways") or llm.get("takeaways") or [],
        "edited_by": ed.get("edited_by"), "speaker_labels": sorted(times, key=lambda k: -times[k]),
        "speaker_times": times, "speaker_choices": speaker_names(s) + [MODERATOR, AUDIENCE],
        "term_fixes": pl.read_json(ws / "term_fixes.json", {}) or {},
        "has_audio": bool(s.archive_path and Path(s.archive_path).exists()),
        "schedule": [e for e in ctx.event.schedule if e.room == s.room_id],
        "start_local": as_aware_utc(s.scheduled_start),
        "summary_saved": "summary" in ed, "voice_first": first, "voice_sample": sample,
        "status_view": status_view(s), "processing": s.status in PROCESSING or s.status == Status.RECORDING,
    }
    view["checklist"] = review_checklist(view, actions) if tr and s.status == Status.DRAFT_IN_DOCS else []
    view["check_done"] = {i.anchor: i.done for i in view["checklist"]}
    view["voice_names"] = {lab: f"Voice {i + 1}" for i, lab in enumerate(view["speaker_labels"])}
    return view


def _load(session_id: int) -> TalkSession:
    try:
        return get_session(get_context(), session_id)
    except KeyError:
        raise HTTPException(404, "no such session") from None


@router.get("/sessions/{session_id}", response_class=HTMLResponse)
def session_page(request: Request, session_id: int, user: User = require("editor")):
    ctx = get_context()
    return _render(request, "session.html", user, **session_view(ctx, _load(session_id)))


def _back(session_id: int, anchor: str = "", done: str = "") -> RedirectResponse:
    return RedirectResponse(f"/sessions/{session_id}{'?done=' + done if done else ''}{anchor}", status_code=303)


@router.get("/sessions/{session_id}/state")
def session_state(session_id: int, user: User = require("editor")):
    """Polled by the session page while a talk is processing: the page reloads when this changes."""
    s = _load(session_id)
    return {"status": s.display_status}


@router.post("/sessions/{session_id}/retry")
def retry(session_id: int, user: User = require("editor")):
    ctx = get_context()
    s = _load(session_id)
    if s.status != Status.FAILED or not s.failed_step:
        raise HTTPException(400, "nothing to retry")
    step = s.failed_step
    update_session(ctx, s.id, status=Status.UPLOADED, failed_step=None, error=None)
    enqueue(ctx, step, session_id=s.id)
    audit(user.email, "session.retry", session_id=s.id, details={"step": step}, engine=ctx.db)
    return _back(session_id, done="retry")


@router.post("/sessions/{session_id}/speakers")
async def set_speakers(request: Request, session_id: int, user: User = require("editor")):
    ctx = get_context()
    s = _load(session_id)
    form = await request.form()
    smap = dict(s.speaker_map)
    for key, value in form.items():
        if key.startswith("map_"):
            raw = key[4:]
            custom = str(form.get(f"custom_{raw}", "")).strip()
            new = custom or str(value).strip()
            if new and new != "__other__":
                smap[raw] = new[:80]
    update_session(ctx, s.id, speaker_map_json=json.dumps(smap))
    audit(user.email, "speakers.mapped", session_id=s.id, details={"map": smap}, engine=ctx.db)
    pl.refresh_after_edit(ctx, s.id)
    return _back(session_id, "#speakers", "speakers")


@router.post("/sessions/{session_id}/quotes/{quote_id}/{decision}")
def review_quote(request: Request, session_id: int, quote_id: int, decision: str, user: User = require("editor")):
    if decision not in ("approve", "reject", "reset"):
        raise HTTPException(404)
    ctx = get_context()
    with db_session(ctx.db) as db:
        q = db.get(Quote, quote_id)
        if q is None or q.session_id != session_id:
            raise HTTPException(404)
        if decision == "approve" and q.check != "verified":
            raise HTTPException(400, "Only word-for-word verified quotes can be approved. "
                                     "Fix the quote text to match the transcript first.")
        q.review = {"approve": "approved", "reject": "rejected", "reset": "pending"}[decision]
        q.reviewed_by, q.reviewed_at = user.email, utcnow()
        db.add(q)
        db.commit()
        db.refresh(q)
    audit(user.email, f"quote.{q.review}", session_id=session_id, object_type="quote", object_id=quote_id,
          details={"check": q.check, "start": q.start}, engine=ctx.db)
    if request.headers.get("hx-request"):
        view = session_view(ctx, _load(session_id))
        quote = templates.env.get_template("_quote.html").render(q=q, s=view["s"])
        checklist = templates.env.get_template("_checklist.html").render(checklist=view["checklist"], oob=True)
        return HTMLResponse(quote + (checklist if view["checklist"] else ""))
    return _back(session_id, "#quotes")


@router.post("/sessions/{session_id}/quotes")
def add_quote(session_id: int, text: str = Form(...), user: User = require("editor")):
    ctx = get_context()
    s = _load(session_id)
    tr = Transcript.load(ctx.workspace(s.id) / "transcript.json")
    c = check_quote(TranscriptIndex(tr), text[:600], s.speaker_map)
    if c.check == "rejected":
        raise HTTPException(400, f"Quote not added: {c.reason}. Copy the words exactly from the transcript.")
    with db_session(ctx.db) as db:
        q = Quote(session_id=s.id, text=c.text, speaker=c.speaker, start=c.start, end=c.end, word_start=c.word_start,
                  word_end=c.word_end, check=c.check, score=c.score, source="editor")
        db.add(q)
        db.commit()
        db.refresh(q)
    audit(user.email, "quote.added", session_id=s.id, object_type="quote", object_id=q.id,
          details={"check": c.check}, engine=ctx.db)
    return _back(session_id, "#quotes", "quote")


@router.post("/sessions/{session_id}/terms")
def fix_term(session_id: int, wrong: str = Form(...), right: str = Form(...), everywhere: str = Form(""),
             user: User = require("editor")):
    ctx = get_context()
    s = _load(session_id)
    wrong, right = wrong.strip()[:80], right.strip()[:80]
    if not wrong or not right:
        raise HTTPException(400, "both fields required")
    path = ctx.workspace(s.id) / "term_fixes.json"
    fixes = pl.read_json(path, {}) or {}
    fixes[wrong] = right
    pl.write_json(path, fixes)
    if everywhere and user.can("admin"):
        _add_to_glossary(ctx, wrong, right)
    audit(user.email, "term.fixed", session_id=s.id, details={"wrong": wrong, "right": right,
                                                               "glossary": bool(everywhere)}, engine=ctx.db)
    pl.refresh_after_edit(ctx, s.id)
    return _back(session_id, "#transcript", "term_glossary" if everywhere and user.can("admin") else "term")


def _add_to_glossary(ctx: Context, wrong: str, right: str) -> None:
    import yaml

    path = ctx.settings.config_dir / "glossary.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    data.setdefault("replacements", {})[wrong.lower()] = right
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    ctx.reload_event()


@router.post("/sessions/{session_id}/editorial")
async def save_editorial(request: Request, session_id: int, user: User = require("editor")):
    ctx = get_context()
    s = _load(session_id)
    form = await request.form()
    path = ctx.workspace(s.id) / "editorial.json"
    ed = pl.read_json(path, {}) or {}
    if "summary" in form:
        ed["summary"] = [p.strip() for p in str(form["summary"]).split("\n\n") if p.strip()][:8]
    if "takeaways" in form:
        ed["takeaways"] = [t.strip("-• ").strip() for t in str(form["takeaways"]).splitlines() if t.strip()][:10]
    aud = ed.get("audience", {})
    for k, v in form.items():
        if k.startswith("paraphrase_") and str(v).strip():
            aud[k[len("paraphrase_"):]] = str(v).strip()[:400]
    ed["audience"] = aud
    ed["edited_by"] = user.email
    pl.write_json(path, ed)
    audit(user.email, "editorial.saved", session_id=s.id, details={"fields": sorted(k for k in form if k != "csrf")},
          engine=ctx.db)
    if s.status in (Status.DRAFT_IN_DOCS,):
        pl.step_publish_draft(ctx, s)
    if any(k.startswith("paraphrase_") for k in form):
        return _back(session_id, "#audience", "paraphrases")
    return _back(session_id, "#summary", "text")


@router.post("/sessions/{session_id}/approve")
def approve(session_id: int, user: User = require("editor")):
    try:
        pl.publish_approved(get_context(), session_id, user.email)
    except pl.StepError as e:
        raise HTTPException(400, str(e)) from e
    return _back(session_id, done="approved")


@router.post("/sessions/{session_id}/unpublish")
def unpublish(session_id: int, reason: str = Form(""), user: User = require("editor")):
    pl.unpublish(get_context(), session_id, user.email, reason)
    return _back(session_id, done="unpublished")


@router.post("/sessions/{session_id}/consent")
def set_consent(session_id: int, recording: str = Form(""), ai_processing: str = Form(""),
                publish_quotes: str = Form(""), publish_full: str = Form(""), note: str = Form(""),
                user: User = require("admin")):
    ctx = get_context()
    s = _load(session_id)
    new = {"consent_recording": bool(recording), "consent_ai_processing": bool(ai_processing),
           "consent_publish_quotes": bool(publish_quotes), "consent_publish_full": bool(publish_full)}
    before = {k: getattr(s, k) for k in new}
    s = update_session(ctx, s.id, **new)
    audit(user.email, "consent.changed", session_id=s.id, details={"before": before, "after": new,
                                                                    "note": note[:200]}, engine=ctx.db)
    _rerun_after_consent(ctx, s, before)
    return _back(session_id, done="consent")


def _rerun_after_consent(ctx: Context, s: TalkSession, before: dict[str, bool]) -> None:
    if s.status == Status.ARCHIVED_ONLY and s.consent_recording:
        update_session(ctx, s.id, status=Status.UPLOADED)
        enqueue(ctx, "normalize", session_id=s.id)
    elif (s.consent_ai_processing and not before["consent_ai_processing"]
          and (ctx.workspace(s.id) / "transcript.json").exists()):
        enqueue(ctx, "summarize", session_id=s.id)
    elif s.status in (Status.DRAFT_IN_DOCS, Status.APPROVED, Status.VERIFIED):
        if s.status == Status.APPROVED and not s.can_publish:
            pl.unpublish(ctx, s.id, "system", "publish consent withdrawn")
        else:
            enqueue(ctx, "publish_draft", session_id=s.id)


@router.post("/sessions/{session_id}/assign")
def assign_schedule(session_id: int, schedule_key: str = Form(...), user: User = require("admin")):
    ctx = get_context()
    s = _load(session_id)
    entry = next((e for e in ctx.event.schedule if e.key == schedule_key), None)
    if entry is None:
        raise HTTPException(400, "unknown schedule entry")
    from ..sessions import to_utc

    update_session(ctx, s.id, schedule_key=entry.key, title=entry.title, room_id=entry.room,
                   speakers_json=json.dumps([{"name": x.name, "company": x.company} for x in entry.speakers]),
                   scheduled_start=to_utc(entry.start), scheduled_end=to_utc(entry.end),
                   consent_recording=entry.consent.recording, consent_ai_processing=entry.consent.ai_processing,
                   consent_publish_quotes=entry.consent.publish_quotes, consent_publish_full=entry.consent.publish_full,
                   diarization=entry.diarization, speaker_map_json="{}", status=Status.UPLOADED, failed_step=None)
    audit(user.email, "session.assigned", session_id=s.id, details={"schedule_key": entry.key}, engine=ctx.db)
    enqueue(ctx, "normalize", session_id=s.id)
    return _back(session_id, done="assigned")


@router.get("/sessions/{session_id}/audio")
def session_audio(session_id: int, format: str = "", user: User = require("editor")):
    s = _load(session_id)
    if not s.archive_path or not Path(s.archive_path).exists():
        raise HTTPException(404, "audio not available (deleted after the retention period?)")
    if format == "m4a":
        from ..pipeline.audio import listen_copy

        out = listen_copy(Path(s.archive_path), get_context().workspace(s.id) / "listen.m4a")
        return FileResponse(out, media_type="audio/mp4")
    return FileResponse(s.archive_path, media_type="audio/ogg")


# --- admin ----------------------------------------------------------------------------------------
@router.post("/admin/pair", response_class=HTMLResponse)
def admin_pair(request: Request, room: str = Form(...), user: User = require("admin")):
    ctx = get_context()
    r = ctx.event.room(room)
    code = new_pairing_code(ctx, r.id, user.email)
    link = pairing_payload(ctx, code)
    return _render(request, "_pairing.html", user, room=r, code=code, link=link, qr=qr_svg(link),
                   expires=utcnow() + timedelta(minutes=10), since=utcnow().isoformat())


@router.post("/admin/devices/{device_id}/revoke")
def admin_revoke(device_id: int, user: User = require("admin")):
    revoke_device(get_context(), device_id, user.email)
    return RedirectResponse("/admin/rooms?done=revoked", status_code=303)


@router.post("/admin/reload")
def admin_reload(user: User = require("admin")):
    ctx = get_context()
    ctx.reload_event()
    audit(user.email, "config.reloaded", engine=ctx.db)
    return RedirectResponse("/admin/hub?done=reload", status_code=303)


# --- phone recorder and local Drive files ----------------------------------------------
@router.get("/recorder", response_class=HTMLResponse)
def recorder_page(request: Request, pair: str = ""):
    return templates.TemplateResponse(request, "recorder.html", {"pair": pair, "event": get_context().event})


@router.get("/drive/{path:path}")
def local_drive_file(path: str, user: User = require("editor")):
    ctx = get_context()
    root = (ctx.settings.data_dir / "drive").resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(404)
    media = "text/html; charset=utf-8" if target.suffix == ".html" else None
    return FileResponse(target, media_type=media)
