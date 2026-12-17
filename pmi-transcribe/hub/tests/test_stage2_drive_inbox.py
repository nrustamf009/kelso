import shutil
from datetime import timedelta

import pytest

from pmi_hub.context import build_context, set_context
from pmi_hub.db.engine import db_session, dispose_engines
from pmi_hub.db.models import InboxFile, TalkSession, utcnow
from pmi_hub.docs_render import DocContent, doc_title, render
from pmi_hub.inbox.watcher import cache_path, poll_once
from pmi_hub.jobs.retention import run_retention
from pmi_hub.jobs.worker import drain
from pmi_hub.llm.client import FakeLlm
from pmi_hub.pipeline.transcript import Segment, Transcript, Word
from pmi_hub.storage.factory import reset_storage_cache

from .conftest import TALK, default_llm, make_settings


@pytest.fixture
def gctx(tmp_path):
    """Context whose storage is the real GoogleDriveStorage code on an in-memory fake Shared Drive."""
    c = build_context(make_settings(tmp_path, STORAGE_BACKEND="dry_run"), fake_diarization=True)
    c.set_llm(FakeLlm(default_llm))
    set_context(c)
    yield c
    set_context(None)
    reset_storage_cache()
    dispose_engines()


def drop_in_inbox(ctx, room_name: str, name: str, data: bytes | None = None, with_sidecars: bool = True) -> str:
    st = ctx.storage()
    parent = st._folder(("Inbox", room_name))
    fid = st.drive.add_file(parent, name, data if data is not None else TALK.read_bytes())
    if with_sidecars:  # fake ASR words for this upload (tests only; real ASR reads the audio)
        local = cache_path(ctx, fid, name)
        local.parent.mkdir(parents=True, exist_ok=True)
        for ext in (".asr.json", ".diar.json"):
            shutil.copyfile(TALK.with_suffix(ext), local.with_suffix(ext))
    return fid


def sessions(ctx) -> list[TalkSession]:
    with db_session(ctx.db) as db:
        from sqlmodel import select

        return list(db.exec(select(TalkSession).order_by(TalkSession.id)))


def test_inbox_file_becomes_review_doc_and_index_row(gctx):
    fake = gctx.storage().drive
    drop_in_inbox(gctx, "Room A", "2027-03-12_0904_keynote.m4a")
    created = poll_once(gctx)
    assert len(created) == 1
    drain(gctx)
    s = sessions(gctx)[0]
    assert s.display_status == "DRAFT_IN_DOCS", s.error
    assert s.title.startswith("Opening keynote") and s.source == "inbox"
    assert "PMBOK" in (gctx.workspace(s.id) / "exports" / f"session-{s.id}.md").read_text()

    review = fake.children(fake.find_path("2027-03 Project Leadership Day", "Room A", "Review")["id"])
    assert len(review) == 1 and review[0]["mimeType"] == "application/vnd.google-apps.document"
    assert review[0]["name"].startswith("[DRAFT] Room A — 2027-03-12 09:00 — Opening keynote")
    html = fake.blobs[review[0]["id"]].decode()
    assert "AI draft, reviewed by: —" in html and "[Audience question — paraphrased]" in html
    assert "Pat from Contoso" not in html  # audience remark never verbatim in a publishable doc

    private = fake.children(fake.find_path("2027-03 Project Leadership Day", "Room A", "Private")["id"])
    names = sorted(f["name"] for f in private)
    assert any(n.startswith("[PRIVATE]") for n in names) and "session-1.srt" in names
    assert "session-1.opus" in names  # the archive lives in Private; the hub deletes raw audio after 60 days
    from pmi_hub.pipeline.steps import step_publish_draft

    st = gctx.storage()
    put_file, sent = st.put_file, []
    st.put_file = lambda folder, name, data, mime: (sent.append(name), put_file(folder, name, data, mime))[1]
    try:
        step_publish_draft(gctx, sessions(gctx)[0])  # re-publishing after an edit does not re-upload the archive
    finally:
        del st.put_file
    assert sent and not any(n.endswith(".opus") for n in sent)
    assert "Pat from Contoso" in fake.blobs[next(f["id"] for f in private if f["name"].startswith("[PRIVATE]"))].decode()

    index = fake.find_path("2027-03 Project Leadership Day", "Index")
    rows = fake.sheets_data[index["id"]]
    assert rows[0][0] == "session_id" and rows[1][0] == "1" and rows[1][5] == "DRAFT_IN_DOCS"
    assert rows[1][7] == s.review_url

    processed = fake.find_path("Inbox", "_processed")
    assert processed and len(fake.children(processed["id"])) == 1
    assert fake.children(fake.find_path("Inbox", "Room A")["id"]) == []


def test_same_file_uploaded_twice_is_not_duplicated(gctx):
    data = TALK.read_bytes()
    drop_in_inbox(gctx, "Room A", "2027-03-12_0904_keynote.m4a", data)
    assert len(poll_once(gctx)) == 1
    drop_in_inbox(gctx, "Room A", "keynote (1).m4a", data)  # re-upload under another name
    assert poll_once(gctx) == []
    drain(gctx)
    assert len(sessions(gctx)) == 1
    with db_session(gctx.db) as db:
        from sqlmodel import select

        statuses = sorted(f.status for f in db.exec(select(InboxFile)))
    assert statuses == ["duplicate", "processed"]


def test_unscheduled_inbox_file_stays_private_and_skips_llm(gctx):
    llm = FakeLlm(default_llm)
    gctx.set_llm(llm)
    drop_in_inbox(gctx, "Room D", "phone recording.m4a")
    poll_once(gctx)
    drain(gctx)
    s = sessions(gctx)[0]
    # unscheduled + created time far from any talk -> no consent at all -> archive only, nothing else
    assert s.title == "Unscheduled recording" and s.display_status == "ARCHIVED_ONLY"
    assert llm.calls == []
    assert s.review_url is None and s.private_url is None


def test_no_publish_consent_means_private_only(gctx):
    # Room B 10:00 "Running a PMO": recording + AI yes, publish no
    drop_in_inbox(gctx, "Room B", "2027-03-12_1001_pmo.m4a")
    poll_once(gctx)
    drain(gctx)
    s = sessions(gctx)[0]
    assert s.display_status == "DRAFT_IN_DOCS" and s.private_url and s.review_url is None


def test_failed_step_marks_session_and_retry_resumes(gctx, monkeypatch):
    from pmi_hub.jobs import queue
    from pmi_hub.pipeline import steps

    calls = {"n": 0}
    original = steps.STEP_FUNCS["publish_draft"]

    def flaky(ctx, s):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise RuntimeError("Drive quota exceeded")
        return original(ctx, s)

    monkeypatch.setitem(steps.STEP_FUNCS, "publish_draft", flaky)
    drop_in_inbox(gctx, "Room A", "2027-03-12_0904_keynote.m4a")
    poll_once(gctx)
    drain(gctx, include_delayed=True)
    s = sessions(gctx)[0]
    assert s.display_status == "FAILED_PUBLISH_DRAFT" and "quota" in s.error
    queue.enqueue(gctx, "publish_draft", session_id=s.id)  # the "Retry step" button
    drain(gctx)
    assert sessions(gctx)[0].display_status == "DRAFT_IN_DOCS"


def test_doc_html_escapes_transcript_and_title_format():
    tr = Transcript(words=[Word("<script>alert(1)</script>", 0, 1, speaker="S0")],
                    segments=[Segment("S0", 0, 1, 0, 1, "<script>alert(1)</script>")])
    from datetime import UTC, datetime

    c = DocContent(kind="review", room_name="Room A", title="Talk", speakers=["Avery"],
                   start=datetime(2027, 3, 12, 17, 30, tzinfo=UTC), duration_s=60, asr_model="m",
                   consent={"publish_full": True, "publish_quotes": True}, transcript=tr, speaker_map={"S0": "Avery"},
                   tz="America/Vancouver")
    assert doc_title(c).startswith("[DRAFT] Room A — 2027-03-12") and doc_title(c).endswith("— Talk — Avery")
    html = render(c)
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_retention_deletes_old_audio_only(ctx, talk):
    from pmi_hub.cli import main

    assert main(["run", str(talk), "--room", "A", "--out", str(talk.parent / "o")]) == 0
    ws = ctx.workspace(1)
    assert (ws / "archive.opus").exists()
    assert run_retention(ctx) == 0  # too new
    assert run_retention(ctx, now=utcnow() + timedelta(days=61)) == 1
    assert not (ws / "archive.opus").exists() and not list(ws.glob("source.m4a"))
    assert (ws / "transcript.json").exists()


def test_local_storage_inbox_flow(ctx):
    inbox = ctx.settings.data_dir / "drive" / "Inbox" / "Room A"
    inbox.mkdir(parents=True)
    shutil.copyfile(TALK, inbox / "2027-03-12_0904_keynote.m4a")
    local = cache_path(ctx, "Inbox/Room A/2027-03-12_0904_keynote.m4a", "2027-03-12_0904_keynote.m4a")
    for ext in (".asr.json", ".diar.json"):
        shutil.copyfile(TALK.with_suffix(ext), local.with_suffix(ext))
    assert len(poll_once(ctx)) == 1
    drain(ctx)
    s = sessions(ctx)[0]
    assert s.display_status == "DRAFT_IN_DOCS"
    assert "PMBOK" in (ctx.workspace(s.id) / "exports" / f"session-{s.id}.md").read_text()  # words really arrived
    assert (ctx.settings.data_dir / "drive" / "2027-03 Project Leadership Day" / "Index.csv").exists()
    assert not any(inbox.iterdir())
