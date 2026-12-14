"""Pipeline steps. Each step reads/writes files in the session workspace and advances the status.

normalize -> transcribe -> diarize -> merge -> summarize -> verify -> publish_draft   (then a human Approves)
Consent gates are enforced here, in code:
  * no consent_recording     -> ARCHIVED_ONLY after normalize (audio kept on the hub, nothing else)
  * no consent_ai_processing -> the LLM is never called (ASR only)
  * no consent_publish_*     -> documents go to Private only; Approve is refused
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlmodel import select

from .. import docs_render
from ..context import Context
from ..db.engine import audit, db_session
from ..db.models import STEPS, Quote, Status, TalkSession, utcnow
from ..llm.summarize import summarize
from ..sessions import as_aware_utc, get_session, set_status, speaker_names, speaker_terms, update_session
from ..storage.base import APPROVED, PRIVATE, REVIEW
from ..verify.quotes import is_publishable, verify_quotes
from . import audio
from .asr.base import build_initial_prompt
from .diarize import Turn, create_diarizer, load_turns, save_turns
from .export import write_all
from .glossary import apply_glossary
from .merge import assign_speakers, build_segments, default_speaker_map
from .transcript import Transcript

log = logging.getLogger(__name__)

NEXT = {STEPS[i][0]: (STEPS[i + 1][0] if i + 1 < len(STEPS) else None) for i in range(len(STEPS))}
STATUS_AFTER = {name: status for name, status, _ in STEPS}


class StepError(RuntimeError):
    pass


# --- workspace files -------------------------------------------------------------------------------
def source_file(ws: Path) -> Path:
    for p in sorted(ws.glob("source.*")):
        if not p.name.endswith(".json"):
            return p
    raise StepError("no source audio in session workspace")


def read_json(path: Path, default: Any = None) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


# --- steps -----------------------------------------------------------------------------------------
def step_normalize(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    src = source_file(ws)
    archive = audio.archive_opus(src, ws / "archive.opus")
    duration = audio.probe_duration(archive) or audio.probe_duration(src)
    if not s.consent_recording:
        update_session(ctx, s.id, archive_path=str(archive), duration_s=duration)
        set_status(ctx, s.id, Status.ARCHIVED_ONLY)
        audit("system", "session.archived_only", session_id=s.id, details={"reason": "no consent_recording"},
              engine=ctx.db)
        return None
    wav = audio.normalize(src, ws / "audio16k.wav")
    update_session(ctx, s.id, audio_path=str(wav), archive_path=str(archive), duration_s=duration)
    return "transcribe"


def step_transcribe(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    glossary = ctx.event.glossary.merged(speaker_terms(s))
    prompt = build_initial_prompt(glossary.terms, speaker_names(s))
    wav = Path(s.audio_path or ws / "audio16k.wav")
    tr = ctx.asr().transcribe_file(wav, language=ctx.settings.asr_language, initial_prompt=prompt)
    tr.save(ws / "asr.json")
    if not tr.words:
        log.warning("session %s: no speech recognized", s.id)
        audit("system", "asr.empty", session_id=s.id, details={"duration": tr.duration}, engine=ctx.db)
    log.info("session %s transcribed: %d words, rtf=%s", s.id, len(tr.words), tr.asr.get("rtf"))
    return "diarize"


def diarization_mode(ctx: Context, s: TalkSession) -> str:
    if ctx.settings.diarization == "off" or s.diarization == "off":
        return "off"
    if s.diarization == "on" or ctx.settings.diarization == "on":
        return "on"
    return "auto"


def step_diarize(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    st = ctx.settings
    mode = diarization_mode(ctx, s)
    d = create_diarizer(mode, model=st.diarization_model, token=st.hf_token, device=ctx.hw.torch_device,
                        fake=ctx.fake_diarization and mode != "off")
    wav = Path(s.audio_path or ws / "audio16k.wav")
    n = len(s.speakers) if mode == "on" and len(s.speakers) > 1 else None
    turns = d.diarize(wav, num_speakers=n)
    save_turns(turns, ws / "diar.json")
    write_json(ws / "diar_meta.json", {"diarizer": d.name, "mode": mode})
    return "merge"


def build_transcript(ctx: Context, s: TalkSession) -> Transcript:
    ws = ctx.workspace(s.id)
    tr = Transcript.load(ws / "asr.json")
    turns = load_turns(ws / "diar.json") if (ws / "diar.json").exists() else [Turn(0, 10**9, "SPEAKER_00")]
    assign_speakers(tr, turns)
    glossary = ctx.event.glossary.merged(speaker_terms(s))
    extra = read_json(ws / "term_fixes.json", {})  # editor term fixes for this session
    glossary.replacements.update(extra)
    apply_glossary(tr, glossary)
    build_segments(tr)
    return tr


def export_meta(ctx: Context, s: TalkSession) -> dict[str, str]:
    start = as_aware_utc(s.scheduled_start)
    return {
        "Room": ctx.event.room(s.room_id).name,
        "Start": start.astimezone(ctx.event.tz).strftime("%Y-%m-%d %H:%M %Z") if start else "—",
        "Speakers": ", ".join(speaker_names(s)) or "—",
        "Status": "AI transcript, not reviewed",
    }


def step_merge(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    tr = build_transcript(ctx, s)
    smap = s.speaker_map or default_speaker_map(tr, speaker_names(s))
    # keep editor choices, add labels that are new
    for k, v in default_speaker_map(tr, speaker_names(s)).items():
        smap.setdefault(k, v)
    update_session(ctx, s.id, speaker_map_json=json.dumps(smap))
    tr.save(ws / "transcript.json")
    write_all(tr, ws / "exports", stem=f"session-{s.id}", title=s.title, meta=export_meta(ctx, s),
              speaker_map=smap)
    return "summarize"


def step_summarize(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    if not s.consent_ai_processing:
        write_json(ws / "llm.json", {"skipped": "no consent_ai_processing"})
        audit("system", "llm.skipped", session_id=s.id, details={"reason": "no consent_ai_processing"},
              engine=ctx.db)
        return "verify"
    if ctx.settings.llm_backend == "none":
        write_json(ws / "llm.json", {"skipped": "LLM disabled"})
        return "verify"
    tr = Transcript.load(ws / "transcript.json")
    st = ctx.settings
    client = ctx.llm()
    res = summarize(tr, client=client, title=s.title, speakers=speaker_names(s), speaker_map=s.speaker_map,
                    attempts=st.llm_attempts, single_pass_max_minutes=st.llm_single_pass_max_minutes,
                    block_minutes=st.llm_block_minutes)
    write_json(ws / "llm.json", res.to_dict())
    audit("system", "llm.summarized", session_id=s.id,
          details={"backend": client.name, "model": client.model, "mode": res.mode,
                   "quote_candidates": len(res.quotes)}, engine=ctx.db)
    return "verify"


def step_verify(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    tr = Transcript.load(ws / "transcript.json")
    llm = read_json(ws / "llm.json", {}) or {}
    candidates = [q["text"] for q in llm.get("quotes", [])]
    checks = verify_quotes(tr, candidates, s.speaker_map)
    with db_session(ctx.db) as db:
        for q in db.exec(select(Quote).where(Quote.session_id == s.id, Quote.source == "llm")):
            db.delete(q)
        for c in checks:
            if c.check == "rejected":
                continue
            db.add(Quote(session_id=s.id, text=c.text, speaker=c.speaker, start=c.start, end=c.end,
                         word_start=c.word_start, word_end=c.word_end, check=c.check, score=c.score))
        db.commit()
    write_json(ws / "quote_checks.json", [c.__dict__ for c in checks])
    return "publish_draft"


# --- documents -------------------------------------------------------------------------------------
def load_quotes(ctx: Context, session_id: int) -> list[Quote]:
    with db_session(ctx.db) as db:
        return list(db.exec(select(Quote).where(Quote.session_id == session_id).order_by(Quote.start)))


def doc_content(ctx: Context, s: TalkSession, kind: str, reviewed_by: str = "") -> docs_render.DocContent:
    ws = ctx.workspace(s.id)
    tr = Transcript.load(ws / "transcript.json") if (ws / "transcript.json").exists() else None
    llm = read_json(ws / "llm.json", {}) or {}
    ed = read_json(ws / "editorial.json", {}) or {}
    audience = {int(k): v for k, v in (llm.get("audience") or {}).items()}
    audience.update({int(k): v for k, v in (ed.get("audience") or {}).items()})
    quotes = []
    for q in load_quotes(ctx, s.id):
        if kind == "approved" and not (tr and is_publishable(tr, q.text, q.word_start, q.word_end, s.speaker_map)):
            continue
        quotes.append(docs_render.DocQuote(q.text, q.speaker, q.start, q.check, q.review))
    diar = read_json(ws / "diar_meta.json", {}) or {}
    return docs_render.DocContent(
        kind=kind, room_name=ctx.event.room(s.room_id).name, title=s.title, speakers=speaker_names(s),
        start=as_aware_utc(s.scheduled_start or s.created_at), duration_s=s.duration_s,
        asr_model=(tr.asr.get("model", "") if tr else ""), consent=docs_render.consent_dict(s), transcript=tr,
        speaker_map=s.speaker_map, summary=ed.get("summary") or llm.get("summary") or [],
        takeaways=ed.get("takeaways") or llm.get("takeaways") or [], quotes=quotes, audience=audience,
        reviewed_by=reviewed_by, diarized_with_pyannote=diar.get("diarizer") == "pyannote",
        event_name=ctx.event.name, tz=ctx.event.timezone,
    )


def room_folder(ctx: Context, s: TalkSession, sub: str) -> tuple[str, ...]:
    return (ctx.event.drive_event_folder, ctx.event.room(s.room_id).name, sub)


def index_row(ctx: Context, s: TalkSession) -> dict[str, Any]:
    start = as_aware_utc(s.scheduled_start or s.created_at)
    return {
        "session_id": s.id, "room": ctx.event.room(s.room_id).name,
        "start": start.astimezone(ctx.event.tz).strftime("%Y-%m-%d %H:%M") if start else "",
        "title": s.title, "speakers": ", ".join(speaker_names(s)), "status": s.display_status,
        "private_url": s.private_url, "review_url": s.review_url, "approved_url": s.approved_url,
        "updated_utc": utcnow().strftime("%Y-%m-%d %H:%M"),
    }


def step_publish_draft(ctx: Context, s: TalkSession) -> str | None:
    ws = ctx.workspace(s.id)
    storage = ctx.storage()
    private = doc_content(ctx, s, "private")
    ref = storage.put_doc(room_folder(ctx, s, PRIVATE), docs_render.doc_title(private), docs_render.render(private),
                          existing_id=s.private_doc_id)
    fields: dict[str, Any] = {"private_doc_id": ref.id, "private_url": ref.url}
    exports = ws / "exports"
    for ext, mime in (("srt", "application/x-subrip"), ("json", "application/json")):
        f = exports / f"session-{s.id}.{ext}"
        if f.exists():
            storage.put_file(room_folder(ctx, s, PRIVATE), f.name, f.read_bytes(), mime)
    # Opus archive (~14 MB/h) next to the Private doc: the hub deletes raw audio after AUDIO_RETENTION_DAYS.
    archive = Path(s.archive_path) if s.archive_path else None
    marker = ws / "archive.uploaded"
    if archive and archive.exists():
        digest = audio.sha256_file(archive)
        if not marker.exists() or marker.read_text().strip() != digest:
            storage.put_file(room_folder(ctx, s, PRIVATE), f"session-{s.id}.opus", archive.read_bytes(), "audio/ogg")
            marker.write_text(digest)
    if s.can_publish and s.status != Status.APPROVED:
        review = doc_content(ctx, s, "review")
        rref = storage.put_doc(room_folder(ctx, s, REVIEW), docs_render.doc_title(review),
                               docs_render.render(review), existing_id=s.review_doc_id)
        fields.update(review_doc_id=rref.id, review_url=rref.url)
    s = update_session(ctx, s.id, **fields)
    if s.status != Status.APPROVED:
        s = set_status(ctx, s.id, Status.DRAFT_IN_DOCS)
    storage.upsert_index(ctx.event.drive_event_folder, index_row(ctx, s))
    audit("system", "doc.draft_published", session_id=s.id, object_type="doc", object_id=ref.id,
          details={"review": "review_doc_id" in fields}, engine=ctx.db)
    return None


def publish_approved(ctx: Context, session_id: int, editor: str) -> TalkSession:
    s = get_session(ctx, session_id)
    if not s.can_publish:
        raise StepError("No publish consent for this session: documents stay in Private.")
    if s.status not in (Status.DRAFT_IN_DOCS, Status.APPROVED):
        raise StepError(f"Session is {s.display_status}; it must reach DRAFT_IN_DOCS first.")
    storage = ctx.storage()
    content = doc_content(ctx, s, "approved", reviewed_by=editor)
    ref = storage.put_doc(room_folder(ctx, s, APPROVED), docs_render.doc_title(content),
                          docs_render.render(content), existing_id=s.approved_doc_id)
    if s.review_doc_id:
        try:
            storage.delete(s.review_doc_id)
        except Exception:  # noqa: BLE001 - draft already gone is fine
            log.warning("could not remove review draft for session %s", s.id)
    s = update_session(ctx, s.id, approved_doc_id=ref.id, approved_url=ref.url, approved_by=editor,
                       approved_at=utcnow(), review_doc_id=None, review_url=None, status=Status.APPROVED)
    storage.upsert_index(ctx.event.drive_event_folder, index_row(ctx, s))
    audit(editor, "session.approved", session_id=s.id, object_type="doc", object_id=ref.id,
          details={"quotes_published": len(content.quotes)}, engine=ctx.db)
    return s


def unpublish(ctx: Context, session_id: int, editor: str, reason: str = "") -> TalkSession:
    s = get_session(ctx, session_id)
    if s.approved_doc_id:
        ctx.storage().delete(s.approved_doc_id)
    s = update_session(ctx, s.id, approved_doc_id=None, approved_url=None, approved_by=None, approved_at=None,
                       status=Status.DRAFT_IN_DOCS)
    audit(editor, "session.unpublished", session_id=s.id, details={"reason": reason[:200]}, engine=ctx.db)
    step_publish_draft(ctx, s)
    return get_session(ctx, s.id)


def refresh_after_edit(ctx: Context, session_id: int) -> None:
    """Editor changed speakers/terms: rebuild transcript, re-check quotes, refresh the draft docs."""
    s = get_session(ctx, session_id)
    ws = ctx.workspace(s.id)
    if not (ws / "asr.json").exists():
        return
    tr = build_transcript(ctx, s)
    tr.save(ws / "transcript.json")
    write_all(tr, ws / "exports", stem=f"session-{s.id}", title=s.title, meta=export_meta(ctx, s),
              speaker_map=s.speaker_map)
    from ..verify.quotes import TranscriptIndex, check_quote

    idx = TranscriptIndex(tr)
    with db_session(ctx.db) as db:
        for q in db.exec(select(Quote).where(Quote.session_id == s.id)):
            c = check_quote(idx, q.text, s.speaker_map)
            q.check = c.check
            if c.check != "rejected":
                q.text, q.speaker, q.start, q.end = c.text, c.speaker, c.start, c.end
                q.word_start, q.word_end, q.score = c.word_start, c.word_end, c.score
            db.add(q)
        db.commit()
    if s.status in (Status.DRAFT_IN_DOCS, Status.APPROVED, Status.VERIFIED):
        step_publish_draft(ctx, get_session(ctx, s.id))


STEP_FUNCS = {
    "normalize": step_normalize,
    "transcribe": step_transcribe,
    "diarize": step_diarize,
    "merge": step_merge,
    "summarize": step_summarize,
    "verify": step_verify,
    "publish_draft": step_publish_draft,
}


def run_step(ctx: Context, session_id: int, step: str) -> str | None:
    """Run one step; on success set the step's status and return the next step (or None)."""
    s = get_session(ctx, session_id)
    nxt = STEP_FUNCS[step](ctx, s)
    s = get_session(ctx, session_id)
    if s.status not in (Status.ARCHIVED_ONLY, Status.DRAFT_IN_DOCS, Status.APPROVED):
        set_status(ctx, session_id, STATUS_AFTER[step])
    return nxt


def run_all(ctx: Context, session_id: int, start: str = "normalize") -> TalkSession:
    """Synchronous run (CLI). Failures mark the session FAILED_<STEP> and re-raise."""
    step: str | None = start
    while step:
        try:
            step = run_step(ctx, session_id, step)
        except Exception as e:
            set_status(ctx, session_id, Status.FAILED, failed_step=step, error=str(e)[:500])
            raise
    return get_session(ctx, session_id)
