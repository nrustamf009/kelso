"""Stage 5: web recorder. Real browser (Playwright/Chromium, fake microphone) against a real uvicorn hub.

Run with `make e2e`. Skipped when Node or Playwright are missing. Set E2E_SECONDS=3600 for the full
60-minute acceptance run from SPEC §9 (default is a short run with the same network-drop scenario).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from sqlmodel import select

from pmi_hub.api.devices import new_pairing_code
from pmi_hub.api.recordings import assemble_recording
from pmi_hub.context import build_context, set_context
from pmi_hub.db.engine import db_session, dispose_engines
from pmi_hub.db.models import Chunk, Job, Recording
from pmi_hub.pipeline import audio
from pmi_hub.storage.factory import reset_storage_cache

from .conftest import TALK, make_settings

pytestmark = pytest.mark.e2e
SCRIPT = Path(__file__).parent / "e2e" / "recorder_e2e.cjs"


def _playwright_ok() -> bool:
    if not shutil.which("node"):
        return False
    r = subprocess.run(["node", "-e", "require('playwright')"], capture_output=True, check=False)
    return r.returncode == 0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def hub(tmp_path):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env_vals = {"HUB_BASE_URL": base, "HUB_PORT": str(port)}
    settings = make_settings(tmp_path, **env_vals)
    env = dict(os.environ)
    env.update({
        "HUB_DATA_DIR": str(settings.data_dir), "HUB_CONFIG_DIR": str(settings.config_dir), "ASR_ENGINE": "fake",
        "LLM_BACKEND": "fake", "STORAGE_BACKEND": "local", "HUB_RUN_WORKERS": "false",
        "HUB_SECRET_KEY": "test-secret", "HUB_ADMIN_PASSWORD": "admin-pass", **env_vals,
    })
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "pmi_hub.api.app:app", "--factory", "--host",
                             "127.0.0.1", "--port", str(port), "--log-level", "warning"], env=env,
                            cwd=Path(__file__).parents[1])
    try:
        for _ in range(100):
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        else:
            raise RuntimeError("hub did not start")
        ctx = build_context(settings)
        set_context(ctx)
        yield ctx, base
    finally:
        proc.terminate()
        proc.wait(timeout=10)
        set_context(None)
        reset_storage_cache()
        dispose_engines()


@pytest.mark.skipif(not _playwright_ok(), reason="needs Node + Playwright")
def test_phone_recorder_survives_drop_interruption_reload_and_uploads_a_file(hub, tmp_path):
    ctx, base = hub
    code = new_pairing_code(ctx, "A", "test")
    seconds = os.environ.get("E2E_SECONDS", "12")
    env = {"E2E_SCREENSHOT": str(tmp_path / "recorder.png"), **os.environ}
    proc = subprocess.run(["node", str(SCRIPT), base, code, seconds, str(TALK)], capture_output=True, text=True,
                          timeout=float(seconds) * 2 + 240, env=env, check=False)
    print(proc.stderr)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    res = json.loads(proc.stdout.strip().splitlines()[-1])
    assert res["room"] == "Room A"
    assert res["errors"] == []
    assert res["overflow"] <= 0, "page fits the phone screen"
    assert res["waitingOffline"] > 0, "parts should queue on the phone while offline"
    assert res["waitingAfterReload"] > 0, "queued parts must survive a page reload"
    assert res["interruptions"] == 1
    assert "uploaded" in res["fileStatus"]

    with db_session(ctx.db) as db:
        recs = db.exec(select(Recording).order_by(Recording.created_at)).all()
        assert len(recs) == 3
        live, resumed, upload = recs
        assert all(r.finalized_at is not None and r.kind == "stream" for r in recs)
        assert live.session_id == resumed.session_id, "the resumed part joins the same talk"
        assert upload.session_id != live.session_id and upload.mime == "audio/mp4"
        for r in recs:
            seqs = sorted(c.seq for c in db.exec(select(Chunk).where(Chunk.recording_id == r.id)))
            assert seqs == list(range(r.expected_chunks)), "every part uploaded exactly once, no gaps"
        assert resumed.expected_chunks == res["recorded"]
        assert len(db.exec(select(Job).where(Job.step == "assemble")).all()) == 2

    # the joined talk is as long as the recording (minus the moment of the interruption)
    sid = assemble_recording(ctx, resumed.id)
    src = next(ctx.workspace(sid).glob("source.*"))
    wav = tmp_path / "check.wav"
    subprocess.run([audio.require_ffmpeg(), "-y", "-loglevel", "error", "-i", str(src), str(wav)], check=True)
    got = audio.probe_duration(wav)
    want = res["durationMs"] / 1000
    assert want - 2.5 <= got <= want + 1.5, f"assembled {got:.1f}s vs recorded {want:.1f}s"

    # the uploaded file arrives byte-for-byte
    sid = assemble_recording(ctx, upload.id)
    got_file = ctx.workspace(sid) / "source.m4a"
    assert hashlib.sha256(got_file.read_bytes()).hexdigest() == hashlib.sha256(TALK.read_bytes()).hexdigest()
