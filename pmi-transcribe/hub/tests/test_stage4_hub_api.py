import hashlib
import re
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from pmi_hub.api.app import app
from pmi_hub.db.engine import db_session, verify_audit_chain
from pmi_hub.db.models import AuditLog, Quote
from pmi_hub.jobs.worker import drain
from pmi_hub.sessions import get_session

from .conftest import TALK


@pytest.fixture
def client(ctx):
    with TestClient(app(ctx)) as c:
        yield c


def csrf_of(c: TestClient) -> str:
    html = c.get("/login").text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def login_admin(c: TestClient) -> str:
    tok = csrf_of(c)
    r = c.post("/auth/password", data={"password": "admin-pass", "csrf": tok}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    return re.search(r'"X-CSRF-Token": "([^"]+)"', c.get("/").text).group(1)


def pair_device(c: TestClient, room: str, name: str = "phone") -> str:
    from pmi_hub.api.devices import new_pairing_code
    from pmi_hub.context import get_context

    code = new_pairing_code(get_context(), room, "test")
    r = c.post("/api/devices/pair", json={"code": code, "device_name": name})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def split_fixture(tmp: Path, seconds: int = 15) -> list[Path]:
    out = tmp / f"chunks-{uuid.uuid4().hex[:6]}"
    out.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(TALK), "-f", "segment", "-segment_time", str(seconds),
                    "-reset_timestamps", "1", "-c", "copy", str(out / "c%03d.m4a")], check=True)
    return sorted(out.glob("c*.m4a"))


def upload_recording(c: TestClient, token: str, schedule_key: str, chunks: list[Path], data_dir: Path) -> str:
    rid = str(uuid.uuid4())
    h = {"Authorization": f"Bearer {token}"}
    r = c.put(f"/api/recordings/{rid}", json={"schedule_key": schedule_key, "mime": "audio/mp4", "kind": "segments"},
              headers=h)
    assert r.status_code == 201, r.text
    assert c.put(f"/api/recordings/{rid}", json={"schedule_key": schedule_key}, headers=h).status_code == 200
    for seq, p in enumerate(chunks):
        data = p.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        r = c.put(f"/api/recordings/{rid}/chunks/{seq}", content=data, headers={**h, "X-Chunk-Sha256": sha})
        assert r.status_code == 201, r.text
        # retry after a lost response: idempotent
        assert c.put(f"/api/recordings/{rid}/chunks/{seq}", content=data,
                     headers={**h, "X-Chunk-Sha256": sha}).status_code == 200
    # fake-ASR sidecars for this recording (tests only)
    rec_dir = data_dir / "recordings" / rid
    for ext in ("asr", "diar"):
        shutil.copyfile(TALK.with_suffix(f".{ext}.json"), rec_dir / f"source.{ext}.json")
    r = c.post(f"/api/recordings/{rid}/finalize", json={"chunk_count": len(chunks)}, headers=h)
    assert r.status_code == 200, r.text
    return rid


KEY_A = "A|2027-03-12T09:00:00-07:00"
KEY_B_PMO = "B|2027-03-12T10:00:00-07:00"


def key_for(ctx, room: str, hhmm: str) -> str:
    return next(e.key for e in ctx.event.schedule if e.room == room and e.start.strftime("%H:%M") == hhmm)


# --- auth ---------------------------------------------------------------------------------------
def test_pages_need_login_and_password_login_needs_csrf(client):
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/admin", follow_redirects=False).status_code == 303
    r = client.post("/auth/password", data={"password": "admin-pass", "csrf": "nope"}, follow_redirects=False)
    assert r.status_code == 403
    r = client.post("/auth/password", data={"password": "wrong", "csrf": csrf_of(client)}, follow_redirects=False)
    assert "Wrong" in r.headers["location"]
    login_admin(client)
    assert client.get("/").status_code == 200 and client.get("/admin").status_code == 200
    assert "Content-Security-Policy" in client.get("/").headers


def test_post_without_csrf_rejected(client, ctx):
    login_admin(client)
    r = client.post("/admin/reload", follow_redirects=False)
    assert r.status_code == 403


def test_google_signin_not_configured(client):
    assert client.post("/auth/google", data={"credential": "x"}).status_code == 400


# --- devices -----------------------------------------------------------------------------------
def test_pairing_code_single_use_and_device_scope(client, ctx):
    from pmi_hub.api.devices import new_pairing_code

    code = new_pairing_code(ctx, "A", "test")
    tok = client.post("/api/devices/pair", json={"code": code}).json()["token"]
    assert client.post("/api/devices/pair", json={"code": code}).status_code == 400  # used
    me = client.get("/api/device/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert me["room_id"] == "A" and all(e["key"].startswith("A|") for e in me["schedule"])
    # a device token is not a login: no access to pages or other APIs
    assert client.get("/", headers={"Authorization": f"Bearer {tok}"}, follow_redirects=False).status_code == 303
    assert client.get("/api/device/me").status_code == 401
    assert client.get("/api/device/me", headers={"Authorization": "Bearer forged"}).status_code == 401


def test_chunk_rules(client, ctx):
    tok = pair_device(client, "A")
    other = pair_device(client, "B")
    h = {"Authorization": f"Bearer {tok}"}
    rid = str(uuid.uuid4())
    client.put(f"/api/recordings/{rid}", json={"schedule_key": key_for(ctx, "A", "09:00")}, headers=h)
    data = b"chunk-zero"
    sha = hashlib.sha256(data).hexdigest()
    url = f"/api/recordings/{rid}/chunks/0"
    assert client.put(url, content=data, headers={**h, "X-Chunk-Sha256": "0" * 64}).status_code == 422
    assert client.put(url, content=data, headers=h).status_code == 400  # no hash header
    assert client.put(url, content=data, headers={**h, "X-Chunk-Sha256": sha}).status_code == 201
    other_data = b"different"
    assert client.put(url, content=other_data, headers={**h, "X-Chunk-Sha256": hashlib.sha256(other_data).hexdigest()}
                      ).status_code == 409
    oh = {"Authorization": f"Bearer {other}", "X-Chunk-Sha256": sha}
    assert client.put(url, content=data, headers=oh).status_code == 403  # another room's device
    r = client.post(f"/api/recordings/{rid}/finalize", json={"chunk_count": 3}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["missing"] == [1, 2]
    with pytest.raises(Exception):
        client.put(f"/api/recordings/{rid}/chunks/1", content=data, headers={**h, "X-Chunk-Sha256": "zz"}).raise_for_status()


def test_revoked_device_rejected(client, ctx):
    tok = pair_device(client, "A")
    tok_csrf = login_admin(client)
    from pmi_hub.db.models import Device

    with db_session(ctx.db) as db:
        dev_id = db.exec(select(Device)).first().id
    r = client.post(f"/admin/devices/{dev_id}/revoke", headers={"X-CSRF-Token": tok_csrf}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/api/device/me", headers={"Authorization": f"Bearer {tok}"}).status_code == 401


def test_no_consent_block_policy(client, ctx):
    ctx.event.no_recording_consent = "block"
    tok = pair_device(client, "C")
    r = client.put(f"/api/recordings/{uuid.uuid4()}", json={"schedule_key": key_for(ctx, "C", "10:00")},
                   headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403


# --- two rooms at once, through to Approved ----------------------------------------------------------
def test_two_rooms_simultaneously_to_approved(client, ctx, tmp_path):
    tok_a, tok_b = pair_device(client, "A", "phone-a"), pair_device(client, "B", "laptop-b")
    chunks = split_fixture(tmp_path)
    assert len(chunks) >= 3
    errors: list[BaseException] = []

    def run(tok, key):
        try:
            upload_recording(client, tok, key, chunks, ctx.settings.data_dir)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(tok_a, key_for(ctx, "A", "09:00"))),
               threading.Thread(target=run, args=(tok_b, key_for(ctx, "B", "10:00")))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    drain(ctx)
    a, b = get_session(ctx, 1), get_session(ctx, 2)
    assert {a.room_id, b.room_id} == {"A", "B"}
    assert a.display_status == "DRAFT_IN_DOCS" and b.display_status == "DRAFT_IN_DOCS", (a.error, b.error)
    sa = a if a.room_id == "A" else b
    assert sa.duration_s and sa.duration_s > 40  # all chunks joined

    csrf = login_admin(client)
    page = client.get(f"/sessions/{sa.id}").text
    assert "Avery Lindqvist" in page and "Approve and publish" in page
    with db_session(ctx.db) as db:
        q = db.exec(select(Quote).where(Quote.session_id == sa.id, Quote.check == "verified")).first()
        near = db.exec(select(Quote).where(Quote.session_id == sa.id, Quote.check == "needs_review")).first()
    hx = {"X-CSRF-Token": csrf, "HX-Request": "true"}
    assert client.post(f"/sessions/{sa.id}/quotes/{near.id}/approve", headers=hx).status_code == 400
    r = client.post(f"/sessions/{sa.id}/quotes/{q.id}/approve", headers=hx)
    assert r.status_code == 200 and "approved" in r.text
    r = client.post(f"/sessions/{sa.id}/approve", headers={"X-CSRF-Token": csrf}, follow_redirects=False)
    assert r.status_code == 303
    s = get_session(ctx, sa.id)
    assert s.display_status == "APPROVED" and s.approved_url and s.review_url is None
    with db_session(ctx.db) as db:
        actions = [e.action for e in db.exec(select(AuditLog).where(AuditLog.session_id == sa.id))]
    assert "quote.approved" in actions and "session.approved" in actions
    assert verify_audit_chain(ctx.db)

    # session without publish consent (Room B PMO talk): approve refused
    sb = b if b.room_id == "B" else a
    assert client.post(f"/sessions/{sb.id}/approve", headers={"X-CSRF-Token": csrf}).status_code == 400

    # unpublish on request
    r = client.post(f"/sessions/{sa.id}/unpublish", data={"reason": "speaker request", "csrf": csrf},
                    follow_redirects=False)
    assert r.status_code == 303 and get_session(ctx, sa.id).display_status == "DRAFT_IN_DOCS"


def test_failed_step_retry_from_web(client, ctx, tmp_path, monkeypatch):
    from pmi_hub.pipeline import steps

    original = steps.STEP_FUNCS["merge"]
    monkeypatch.setitem(steps.STEP_FUNCS, "merge", lambda c, s: (_ for _ in ()).throw(RuntimeError("disk full")))
    tok = pair_device(client, "A")
    upload_recording(client, tok, key_for(ctx, "A", "09:00"), split_fixture(tmp_path), ctx.settings.data_dir)
    drain(ctx, include_delayed=True)
    s = get_session(ctx, 1)
    assert s.display_status == "FAILED_MERGE"
    csrf = login_admin(client)
    assert "Retry this step" in client.get(f"/sessions/{s.id}").text
    monkeypatch.setitem(steps.STEP_FUNCS, "merge", original)
    assert client.post(f"/sessions/{s.id}/retry", headers={"X-CSRF-Token": csrf}, follow_redirects=False).status_code == 303
    drain(ctx)
    assert get_session(ctx, 1).display_status == "DRAFT_IN_DOCS"


def test_editor_speaker_and_term_fixes(client, ctx, tmp_path):
    tok = pair_device(client, "A")
    upload_recording(client, tok, key_for(ctx, "A", "09:00"), split_fixture(tmp_path), ctx.settings.data_dir)
    drain(ctx)
    csrf = login_admin(client)
    s = get_session(ctx, 1)
    moderator = next(k for k, v in s.speaker_map.items() if v == "Moderator")
    r = client.post("/sessions/1/speakers", data={f"map_{moderator}": "Moderator", f"custom_{moderator}": "Jamie Park",
                                                   "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303 and get_session(ctx, 1).speaker_map[moderator] == "Jamie Park"
    r = client.post("/sessions/1/terms", data={"wrong": "hybrid teams", "right": "hybrid project teams", "csrf": csrf},
                    follow_redirects=False)
    assert r.status_code == 303
    md = (ctx.workspace(1) / "exports" / "session-1.md").read_text()
    assert "**Jamie Park**" in md and "hybrid project teams" in md
    r = client.post("/sessions/1/editorial", data={"summary": "Edited para one.\n\nEdited para two.",
                                                   "takeaways": "One\nTwo\nThree", "csrf": csrf}, follow_redirects=False)
    assert r.status_code == 303
    review_html = next((ctx.settings.data_dir / "drive").rglob("Review/*.html")).read_text()
    assert "Edited para two." in review_html and "Jamie Park" in review_html


def test_board_sse_streams(client, ctx):
    csrf = login_admin(client)  # noqa: F841
    assert "Room A" in client.get("/partials/board").text
    with client.stream("GET", "/events/board") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        first = next(r.iter_lines())
        assert first == "event: board"


def test_admin_pairing_qr(client, ctx):
    csrf = login_admin(client)
    r = client.post("/admin/pair", data={"room": "A"}, headers={"X-CSRF-Token": csrf})
    assert r.status_code == 200 and "<svg" in r.text and "/recorder?pair=" in r.text
