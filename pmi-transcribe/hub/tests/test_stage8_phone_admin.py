"""Phones-only operation: the event (schedule, consent, rooms, people) is managed from the admin pages."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import select

from pmi_hub.api.app import app
from pmi_hub.api.auth import role_for
from pmi_hub.db.engine import db_session
from pmi_hub.db.models import AuditLog, Status
from pmi_hub.jobs.worker import drain
from pmi_hub.sessions import get_session

from .test_stage4_hub_api import client, key_for, login_admin, pair_device, split_fixture, upload_recording  # noqa: F401


def talk_form(**over: str) -> dict[str, str]:
    base = {"original_key": "", "room": "C", "day": "2027-03-12", "start": "15:00", "end": "15:30",
            "title": "Agile in government", "speakers": "Dana Fox (Fictional Agency)\nLee Park",
            "recording": "1", "ai_processing": "1", "diarization": "auto", "note": "form #31"}
    base.update(over)
    return base


def actions(ctx) -> list[str]:
    with db_session(ctx.db) as db:
        return [a.action for a in db.exec(select(AuditLog).order_by(AuditLog.id))]


def test_add_edit_delete_talk_from_phone(client, ctx):  # noqa: F811
    csrf = login_admin(client)
    r = client.post("/admin/schedule/save", data={**talk_form(), "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303, r.text
    talk = next(e for e in ctx.event.schedule if e.title == "Agile in government")
    assert [s.label() for s in talk.speakers] == ["Dana Fox (Fictional Agency)", "Lee Park"]
    assert talk.consent.recording and talk.consent.ai_processing and not talk.consent.publish_full
    csv_text = (ctx.settings.config_dir / "schedule.csv").read_text()
    assert "Agile in government" in csv_text and "Dana Fox (Fictional Agency); Lee Park" in csv_text
    assert "schedule.saved" in actions(ctx)

    # overlap in the same room is refused, and the form keeps what was typed
    r = client.post("/admin/schedule/save", data={**talk_form(start="15:15", end="15:45", title="Clash"),
                                                  "csrf": csrf})
    assert r.status_code == 400 and "Overlaps" in r.text and 'value="Clash"' in r.text

    # consent change without a note is refused
    r = client.post("/admin/schedule/save", data={**talk_form(original_key=talk.key, publish_full="1", note=""),
                                                  "csrf": csrf})
    assert r.status_code == 400 and "signed form" in r.text

    # move it: the key changes, the old one disappears
    r = client.post("/admin/schedule/save", data={**talk_form(original_key=talk.key, start="16:00", end="16:30"),
                                                  "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    keys = [e.key for e in ctx.event.schedule if e.title == "Agile in government"]
    assert len(keys) == 1 and "T16:00" in keys[0]

    r = client.post("/admin/schedule/delete", data={"key": keys[0], "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    assert not any(e.title == "Agile in government" for e in ctx.event.schedule)
    history = list((ctx.settings.config_dir / ".history").glob("schedule-*.csv"))
    assert len(history) == 3  # every previous version kept


def test_consent_change_in_schedule_updates_recorded_session(client, ctx, tmp_path: Path):  # noqa: F811
    csrf = login_admin(client)
    key = key_for(ctx, "B", "10:00")  # PMO talk: publish consent = no
    tok = pair_device(client, "B")
    upload_recording(client, tok, key, split_fixture(tmp_path), ctx.settings.data_dir)
    drain(ctx)
    with db_session(ctx.db) as db:
        from pmi_hub.db.models import TalkSession

        sid = db.exec(select(TalkSession).where(TalkSession.schedule_key == key)).one().id
    s = get_session(ctx, sid)
    assert s.status == Status.DRAFT_IN_DOCS and not s.can_publish and not s.review_doc_id

    e = next(x for x in ctx.event.schedule if x.key == key)
    form = talk_form(original_key=key, room="B", start="10:00", end="10:50", title=e.title,
                     speakers=e.speakers[0].label(), publish_quotes="1", publish_full="1", note="form #8 signed")
    page = client.get(f"/admin/schedule/edit?key={key}")
    assert "Already recorded" in page.text and "Delete this talk" not in page.text
    r = client.post("/admin/schedule/save", data={**form, "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    drain(ctx)
    s = get_session(ctx, sid)
    assert s.can_publish and s.review_doc_id, "a Review draft is made once publishing is allowed"
    assert "consent.changed" in actions(ctx)
    r = client.post("/admin/schedule/delete", data={"key": key, "csrf": csrf})
    assert r.status_code == 400  # recorded talks cannot be deleted


def test_rooms_and_people_from_phone(client, ctx):  # noqa: F811
    csrf = login_admin(client)
    assert client.post("/admin/rooms", data={"room_id": "E", "name": "Room E (atrium)", "csrf": csrf},
                       follow_redirects=False).status_code == 303
    assert ctx.event.room("E").name == "Room E (atrium)"
    client.post("/admin/rooms", data={"room_id": "A", "name": "Main hall", "csrf": csrf})
    assert ctx.event.room("A").name == "Main hall" and len(ctx.event.rooms) == 5
    assert client.post("/admin/rooms", data={"room_id": "../x", "name": "bad", "csrf": csrf}).status_code == 400

    assert role_for("new.editor@example.org") is None
    client.post("/admin/people", data={"email": "New.Editor@example.org", "role": "editor", "csrf": csrf})
    assert role_for("new.editor@example.org") == "editor"
    assert "new.editor@example.org" in client.get("/admin/people").text
    client.post("/admin/people/remove", data={"email": "new.editor@example.org", "csrf": csrf})
    assert role_for("new.editor@example.org") is None
    assert client.post("/admin/people", data={"email": "nope", "csrf": csrf}).status_code == 400


def test_pairing_offers_share_link_for_any_phone(client, ctx):  # noqa: F811
    tok = login_admin(client)  # htmx sends the CSRF token in a header
    r = client.post("/admin/pair", data={"room": "A"}, headers={"X-CSRF-Token": tok})
    assert r.status_code == 200
    assert "data-share=" in r.text and "/recorder?pair=" in r.text and "Share link to the phone" in r.text


def test_admin_pages_are_mobile_friendly(ctx):
    with TestClient(app(ctx)) as c:
        login_admin(c)
        for path in ("/", "/admin", "/admin/schedule", "/admin/schedule/edit"):
            html = c.get(path).text
            assert 'name="viewport" content="width=device-width' in html, path


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3

    from sqlalchemy import text

    from pmi_hub.db.engine import dispose_engines, get_engine

    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE "recording" (id VARCHAR PRIMARY KEY, device_id VARCHAR)')  # a v1 table, no group_id
    con.commit()
    con.close()
    eng = get_engine(path)
    with eng.connect() as conn:
        cols = {row[1] for row in conn.execute(text('PRAGMA table_info("recording")'))}
    dispose_engines()
    assert "group_id" in cols
