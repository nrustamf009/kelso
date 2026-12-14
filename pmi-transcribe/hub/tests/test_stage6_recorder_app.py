"""Stage 6: the Android app's upload core (recorder/src/core, TypeScript) against a real hub.

Runs the app's own Uploader in Node with a real AAC-ADTS file that grows like the phone's recording, with Wi-Fi
drops, lost responses and an app restart. The hub must end up with a byte-identical file that decodes fully.
Skipped when Node or the recorder's node_modules are missing (`make recorder-install`).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from sqlmodel import select

from pmi_hub.api.devices import new_pairing_code
from pmi_hub.api.recordings import assemble_recording
from pmi_hub.db.engine import db_session
from pmi_hub.db.models import Recording
from pmi_hub.pipeline import audio

from .conftest import TALK
from .test_stage5_recorder_e2e import hub  # noqa: F401  (fixture)

pytestmark = pytest.mark.e2e
RECORDER = Path(__file__).parents[2] / "recorder"


@pytest.mark.skipif(not shutil.which("node") or not (RECORDER / "node_modules").exists(),
                    reason="needs Node and recorder/node_modules")
def test_app_uploader_against_real_hub(hub, tmp_path):  # noqa: F811
    ctx, base = hub
    adts = tmp_path / "talk.aac"
    subprocess.run([audio.require_ffmpeg(), "-y", "-loglevel", "error", "-i", str(TALK), "-ac", "1", "-ar", "48000",
                    "-c:a", "aac", "-b:a", "64k", "-f", "adts", str(adts)], check=True)
    code = new_pairing_code(ctx, "A", "test")
    token = httpx.post(f"{base}/api/devices/pair", json={"code": code, "device_name": "node"}).json()["token"]
    key = next(e.key for e in ctx.event.schedule if e.room == "A" and e.consent.recording)
    out = tmp_path / "out.json"
    env = dict(os.environ, HUB_URL=base, HUB_TOKEN=token, AUDIO_FILE=str(adts), WORK_FILE=str(tmp_path / "rec.aac"),
               OUT_JSON=str(out), SCHEDULE_KEY=key)
    p = subprocess.run(["node", "--test", "--test-reporter=spec", "test/hub.integration.test.ts"], cwd=RECORDER,
                       env=env, capture_output=True, text=True, timeout=300, check=False)
    assert p.returncode == 0, p.stdout + p.stderr
    res = json.loads(out.read_text())
    assert res["dropped"] > 0

    with db_session(ctx.db) as db:
        rec = db.get(Recording, res["rid"])
        assert rec is not None and rec.finalized_at is not None and rec.mime == "audio/aac"
        assert len(db.exec(select(Recording)).all()) == 1
    sid = assemble_recording(ctx, res["rid"])
    src = ctx.workspace(sid) / "source.aac"
    assert hashlib.sha256(src.read_bytes()).hexdigest() == hashlib.sha256(adts.read_bytes()).hexdigest()
    wav = tmp_path / "check.wav"
    subprocess.run([audio.require_ffmpeg(), "-y", "-loglevel", "error", "-i", str(src), str(wav)], check=True)
    assert abs(audio.probe_duration(wav) - audio.probe_duration(TALK)) < 0.5
