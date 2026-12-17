"""Stage 9: the redesigned pages (no browser). The browser journey is in test_stage9_journey_e2e.py."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from pmi_hub.api.app import app
from pmi_hub.api.ui import status_view
from pmi_hub.db.engine import db_session
from pmi_hub.db.models import Status, TalkSession
from pmi_hub.demo import seed
from pmi_hub.hardware import detect
from pmi_hub.health import run_checks

from .test_stage4_hub_api import client, login_admin  # noqa: F401


def google_login(c: TestClient, ctx, monkeypatch, email: str) -> None:
    """Sign in through the Google callback with a verified token (verification itself is Google's code)."""
    from google.oauth2 import id_token

    monkeypatch.setattr(ctx.settings, "google_signin_client_id", "test-client")
    monkeypatch.setattr(id_token, "verify_oauth2_token", lambda *a, **k: {"email": email, "email_verified": True})
    c.cookies.set("g_csrf_token", "x")
    r = c.post("/auth/google", data={"credential": "t", "g_csrf_token": "x"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers


@pytest.fixture
def demo(ctx):
    ids = seed(ctx)
    assert len(ids) == 6
    with db_session(ctx.db) as db:
        return {s.id: s for s in db.exec(select(TalkSession))}


def test_demo_has_a_talk_in_every_state(demo):
    labels = sorted(status_view(s).label for s in demo.values())
    assert labels == sorted(["Ready for review", "Published", "Private only", "Needs attention", "Audio only",
                             "Private only"])
    failed = next(s for s in demo.values() if s.status == Status.FAILED)
    assert status_view(failed).hint.startswith("Writing the summary failed")


def test_home_and_talks_speak_plainly(client, ctx, demo):  # noqa: F811
    login_admin(client)
    home = client.get("/").text
    # Home lists each talk that waits for a person, with what exactly is left and one button
    assert "Waiting for you" in home
    assert "Writing the summary failed: Ollama is not running on the hub" in home and "Try again" in home
    assert "Opening keynote" in home and "Check who is speaking" in home and ">Review</a>" in home
    assert "Recorded outside the schedule" in home and "Assign a talk" in home
    assert "DRAFT_IN_DOCS" not in home and "FAILED_" not in home
    review = client.get("/sessions?show=review").text
    assert "Opening keynote" in review and "Board meeting" not in review
    assert "Board meeting" in client.get("/sessions?status=FAILED").text  # old links still work
    assert 'class="count"' in home  # the Talks tab shows how many wait for a person


def test_review_page_guides_the_editor(client, ctx, demo):  # noqa: F811
    login_admin(client)
    sid = next(i for i, s in demo.items() if s.status == Status.DRAFT_IN_DOCS and s.can_publish)
    page = client.get(f"/sessions/{sid}").text
    for text in ("Ready for review", "Check who is speaking", "Approve or reject quotes",
                 "Rewrite audience questions without names", "Approve and publish", "Voice 1", "Someone else…"):
        assert text in page, text
    # deciding a quote answers with the quote and an updated checklist (htmx out-of-band)
    tok = login_admin(client)
    from pmi_hub.db.models import Quote

    with db_session(ctx.db) as db:
        q = db.exec(select(Quote).where(Quote.session_id == sid, Quote.check == "verified")).first()
    r = client.post(f"/sessions/{sid}/quotes/{q.id}/approve", headers={"HX-Request": "true", "X-CSRF-Token": tok})
    assert r.status_code == 200 and "Approved" in r.text and 'id="checklist" hx-swap-oob="true"' in r.text
    # "Someone else…" without a name changes nothing
    r = client.post(f"/sessions/{sid}/speakers", data={"map_SPEAKER_00": "__other__", "custom_SPEAKER_00": "",
                                                       "csrf": tok}, follow_redirects=False)
    assert r.headers["location"].startswith(f"/sessions/{sid}?done=speakers")
    with db_session(ctx.db) as db:
        assert "__other__" not in db.get(TalkSession, sid).speaker_map_json


def test_saved_message_only_for_known_keys(client, ctx, demo):  # noqa: F811
    login_admin(client)
    assert "Speakers saved" in client.get("/sessions/1?done=speakers").text
    page = client.get("/sessions/1?done=<script>alert(1)</script>").text
    assert "alert(1)" not in page and 'class="toast' not in page


def test_processing_page_polls_its_state(client, ctx, demo):  # noqa: F811
    login_admin(client)
    from pmi_hub.sessions import update_session

    update_session(ctx, 1, status=Status.TRANSCRIBED)
    page = client.get("/sessions/1").text
    assert 'data-poll="/sessions/1/state"' in page and "Step 3 of 7" in page
    assert client.get("/sessions/1/state").json() == {"status": "TRANSCRIBED"}


def test_listening_copy_for_iphone(client, ctx, demo):  # noqa: F811
    login_admin(client)
    r = client.get("/sessions/1/audio?format=m4a")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/mp4" and len(r.content) > 1000
    r = client.get("/sessions/1/audio?format=m4a", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100  # Safari needs range requests


def test_admin_screens(client, ctx, demo):  # noqa: F811
    tok = login_admin(client)
    for path, text in [("/admin", "Rooms and phones"), ("/admin/rooms", "Pair a phone"), ("/admin/people", "Add someone"),
                       ("/admin/hub", "Speech to text"), ("/admin/audit", "Tamper check OK"),
                       ("/admin/schedule", "Add a talk")]:
        r = client.get(path)
        assert r.status_code == 200 and text in r.text, path
    # pairing: the admin sees "waiting", then "paired" (and polling stops with 286)
    r = client.post("/admin/pair", data={"room": "B"}, headers={"X-CSRF-Token": tok})
    import re

    since = re.search(r"since=([^\"&]+)", r.text).group(1)
    code = re.search(r"pair=([A-Z0-9]{8})", r.text).group(1)
    from urllib.parse import unquote

    status = f"/admin/pair/status?room=B&since={since}"
    assert "Waiting for the phone" in client.get(unquote(status) if "%" not in since else status).text
    client.post("/api/devices/pair", json={"code": code, "device_name": "Room B iPhone"})
    r = client.get(status)
    assert r.status_code == 286 and "Paired: Room B iPhone" in r.text


def test_editor_cannot_open_admin(client, ctx, demo, monkeypatch):  # noqa: F811
    tok = login_admin(client)
    client.post("/admin/people", data={"email": "ed@example.org", "role": "editor", "csrf": tok})
    with TestClient(app(ctx)) as ed:
        google_login(ed, ctx, monkeypatch, "ed@example.org")
        home = ed.get("/").text
        assert 'href="/admin"' not in home and "Editor" in home
        assert ed.get("/admin/rooms").status_code == 403 and ed.get("/admin/people").status_code == 403
        assert ed.get("/sessions/1").status_code == 200


def test_health_checks_in_plain_language(ctx):
    checks = run_checks(ctx.settings, detect(), probe_network=False)
    names = [c.name for c in checks]
    assert {"Audio tools (ffmpeg)", "Speech to text", "Google Drive", "Phone access (HTTPS)", "Disk space"} <= set(names)
    https = next(c for c in checks if c.name == "Phone access (HTTPS)")
    assert https.level == "warn" and "tailscale funnel" in https.fix


def test_errors_are_pages_for_people_and_json_for_devices(client, ctx, demo):  # noqa: F811
    tok = login_admin(client)
    html = {"Accept": "text/html,application/xhtml+xml"}
    r = client.post("/sessions/1/quotes", data={"text": "Project managers are wizards of time travel.", "csrf": tok},
                    headers={**html, "Referer": "http://testserver/sessions/1"})
    assert r.status_code == 400 and "Quote not added" in r.text and 'href="http://testserver/sessions/1"' in r.text
    assert "Not found" in client.get("/sessions/999", headers=html).text
    assert client.get("/sessions/999").json() == {"detail": "no such session"}
    assert client.post("/api/devices/pair", json={"code": "ZZZZZZZZ"}, headers=html).json()["detail"]
