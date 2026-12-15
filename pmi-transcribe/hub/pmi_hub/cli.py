"""Command line: `pmi-transcribe <command>`."""

from __future__ import annotations

import argparse
import logging
import shutil
import sys
from datetime import datetime
from pathlib import Path

CONSENT_KEYS = {"recording": "recording", "ai": "ai_processing", "quotes": "publish_quotes", "full": "publish_full"}


def _ctx():
    from .context import get_context

    return get_context()


def cmd_doctor(args: argparse.Namespace) -> int:
    from .hardware import detect
    from .settings import get_settings

    s = get_settings()
    hw = detect()
    ok = True
    print(f"Hardware: {hw.summary()}")
    print(f"ffmpeg: {shutil.which('ffmpeg') or 'MISSING (brew install ffmpeg / apt install ffmpeg)'}")
    ok &= bool(shutil.which("ffmpeg"))
    engine = s.asr_engine if s.asr_engine != "auto" else hw.asr_engine
    print(f"ASR: engine={engine} model={s.asr_model}")
    try:
        import pyannote.audio  # noqa: F401

        diar = "pyannote installed" + ("" if s.hf_token else " (HF_TOKEN not set: needed once to download)")
    except ImportError:
        diar = "pyannote NOT installed (diarization falls back to one speaker)"
    print(f"Diarization: mode={s.diarization}; {diar}")
    if s.llm_backend == "ollama":
        import httpx

        try:
            tags = httpx.get(f"{s.ollama_url}/api/tags", timeout=3).json().get("models", [])
            names = [t.get("name") for t in tags]
            have = s.ollama_model in names or f"{s.ollama_model}:latest" in names
            state = "OK" if have else f"MISSING -> ollama pull {s.ollama_model}"
            print(f"Ollama: running; model {s.ollama_model}: {state}")
        except Exception:  # noqa: BLE001
            print(f"Ollama: NOT reachable at {s.ollama_url} (install from ollama.com, then `ollama serve`)")
    else:
        print(f"LLM backend: {s.llm_backend}")
    print(f"Storage: {s.storage_backend}")
    print(f"Data dir: {s.data_dir}")
    print(f"Paid fallback: {'ENABLED' if s.paid_fallback_enabled else 'off'}")
    return 0 if ok else 1


def cmd_run(args: argparse.Namespace) -> int:
    from .pipeline.steps import STEP_FUNCS, run_step
    from .sessions import attach_source, create_session, set_status, time_from_filename

    ctx = _ctx()
    src = Path(args.file).resolve()
    if not src.exists():
        print(f"File not found: {src}", file=sys.stderr)
        return 2
    room = ctx.event.room(args.room)
    when = None
    if args.at:
        when = datetime.fromisoformat(args.at).replace(tzinfo=ctx.event.tz)
    else:
        when = time_from_filename(src.name, ctx.event.tz)
    entry = ctx.event.find_session(room.id, when) if when else None
    override = None
    if args.consent is not None:
        given = {k.strip() for k in args.consent.split(",") if k.strip()}
        unknown = given - set(CONSENT_KEYS)
        if unknown:
            print(f"Unknown consent keys: {unknown}. Use: {','.join(CONSENT_KEYS)}", file=sys.stderr)
            return 2
        override = {v: (k in given) for k, v in CONSENT_KEYS.items()}
    elif entry is None:
        override = {"recording": True, "ai_processing": False, "publish_quotes": False, "publish_full": False}
    s = create_session(ctx, room_id=room.id, entry=entry, source="cli", source_ref=src.name, title=args.title,
                       speakers=args.speaker or None, consent_override=override, status="UPLOADED")
    if args.diarization:
        from .sessions import update_session

        update_session(ctx, s.id, diarization=args.diarization)
    attach_source(ctx, s.id, src)
    print(f"Session {s.id}: {s.title!r} in {room.name}"
          + (f" (scheduled {entry.start:%Y-%m-%d %H:%M})" if entry else " (unscheduled)"))
    step: str | None = "normalize"
    while step:
        print(f"  - {step} ...", flush=True)
        try:
            nxt = run_step(ctx, s.id, step)
        except Exception as e:
            set_status(ctx, s.id, "FAILED", failed_step=step, error=str(e)[:500])
            print(f"FAILED at {step}: {e}", file=sys.stderr)
            return 1
        if step == args.until or step not in STEP_FUNCS:
            break
        step = nxt
    from .sessions import get_session

    s = get_session(ctx, s.id)
    ws = ctx.workspace(s.id)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for f in sorted((ws / "exports").glob("*")):
        shutil.copyfile(f, out / f.name)
        copied.append(f.name)
    tr_meta = (ws / "asr.json")
    if tr_meta.exists():
        import json

        asr = json.loads(tr_meta.read_text()).get("asr", {})
        print(f"ASR: {asr.get('engine')} {asr.get('model')} RTF={asr.get('rtf')}")
    print(f"Status: {s.display_status}")
    if s.private_url:
        print(f"Private doc: {s.private_url}")
    if s.review_url:
        print(f"Review doc: {s.review_url}")
    print(f"Exports in {out}: {', '.join(copied) or '(none)'}")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .settings import get_settings

    s = get_settings()
    kw = {}
    if s.tls_cert and s.tls_key:
        kw = {"ssl_certfile": str(s.tls_cert), "ssl_keyfile": str(s.tls_key)}
    uvicorn.run("pmi_hub.api.app:app", factory=True, host=args.host or s.host, port=args.port or s.port,
                reload=args.reload, log_level="info", **kw)
    return 0


def cmd_inbox_poll(args: argparse.Namespace) -> int:
    from .inbox.watcher import poll_once

    created = poll_once(_ctx())
    print(f"Inbox: {len(created)} new session(s): {created}")
    return 0


def cmd_retention(args: argparse.Namespace) -> int:
    from .jobs.retention import run_retention

    n = run_retention(_ctx(), dry_run=args.dry_run)
    print(f"Retention: {'would delete' if args.dry_run else 'deleted'} audio of {n} session(s)")
    return 0


def cmd_google_login(args: argparse.Namespace) -> int:
    from .settings import get_settings
    from .storage.google_drive import oauth_login

    print(f"Token saved to {oauth_login(get_settings())}")
    return 0


def cmd_audit_verify(args: argparse.Namespace) -> int:
    from .db.engine import verify_audit_chain

    ok = verify_audit_chain(_ctx().db)
    print("audit_log chain OK" if ok else "audit_log chain BROKEN")
    return 0 if ok else 1


def cmd_pair(args: argparse.Namespace) -> int:
    from .api.devices import new_pairing_code

    ctx = _ctx()
    code = new_pairing_code(ctx, ctx.event.room(args.room).id, "cli")
    print(f"Pairing code for {args.room}: {code} (valid 10 minutes)")
    print(f"Phone recorder link (any phone; Share it to the room phone): {ctx.settings.base_url}/recorder?pair={code}")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="pmi-transcribe", description="PMI Transcribe hub")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check hardware, ffmpeg, models, Ollama, storage").set_defaults(fn=cmd_doctor)

    r = sub.add_parser("run", help="process one recording file end to end")
    r.add_argument("file")
    r.add_argument("--room", required=True)
    r.add_argument("--at", help="local start time 'YYYY-MM-DD HH:MM' to match the schedule")
    r.add_argument("--title")
    r.add_argument("--speaker", action="append", help="speaker name (repeatable)")
    r.add_argument("--consent", help="override consent: comma list of recording,ai,quotes,full")
    r.add_argument("--diarization", choices=["off", "auto", "on"])
    r.add_argument("--until", default="publish_draft",
                   choices=["normalize", "transcribe", "diarize", "merge", "summarize", "verify", "publish_draft"])
    r.add_argument("--out", default="out")
    r.set_defaults(fn=cmd_run)

    sv = sub.add_parser("serve", help="run the hub web server (+ workers)")
    sv.add_argument("--host")
    sv.add_argument("--port", type=int)
    sv.add_argument("--reload", action="store_true")
    sv.set_defaults(fn=cmd_serve)

    sub.add_parser("inbox-poll", help="check Drive Inbox once").set_defaults(fn=cmd_inbox_poll)
    rt = sub.add_parser("retention", help="delete raw audio older than AUDIO_RETENTION_DAYS")
    rt.add_argument("--dry-run", action="store_true")
    rt.set_defaults(fn=cmd_retention)
    sub.add_parser("google-login", help="OAuth login for a normal Google account").set_defaults(fn=cmd_google_login)
    sub.add_parser("audit-verify", help="check the audit_log hash chain").set_defaults(fn=cmd_audit_verify)
    pr = sub.add_parser("pair", help="print a device pairing code for a room")
    pr.add_argument("--room", required=True)
    pr.set_defaults(fn=cmd_pair)

    args = p.parse_args(argv)
    return int(args.fn(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
