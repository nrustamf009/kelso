"""Stage 9: the whole product on phones, in a real browser against a real hub with its workers running.

Admin adds a talk and pairs a room phone; the phone records (microphone fed from the synthetic talk); the hub
transcribes (fake ASR words), summarizes (DEMO LLM) and makes documents; the admin reviews, approves, checks the
published document and unpublishes. See tests/e2e/journey_e2e.cjs. Run with `make e2e`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

from pmi_hub.pipeline import audio

from .conftest import TALK, make_settings
from .test_stage5_recorder_e2e import _free_port, _playwright_ok

pytestmark = pytest.mark.e2e
SCRIPT = Path(__file__).parent / "e2e" / "journey_e2e.cjs"


@pytest.mark.skipif(not _playwright_ok(), reason="needs Node + Playwright")
def test_whole_product_on_phones(tmp_path):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    settings = make_settings(tmp_path, HUB_BASE_URL=base, HUB_PORT=str(port))
    wav = audio.normalize(TALK, tmp_path / "talk.wav")
    env = dict(os.environ)
    env.update({
        "HUB_DATA_DIR": str(settings.data_dir), "HUB_CONFIG_DIR": str(settings.config_dir), "ASR_ENGINE": "fake",
        "LLM_BACKEND": "fake", "STORAGE_BACKEND": "local", "HUB_RUN_WORKERS": "true", "DIARIZATION": "auto",
        "HUB_SECRET_KEY": "test-secret", "HUB_ADMIN_PASSWORD": "admin-pass", "HUB_BASE_URL": base,
        "HUB_PORT": str(port), "INBOX_POLL_SECONDS": "3600",
        "FAKE_ASR_SIDECAR": str(TALK.with_suffix(".asr.json")), "FAKE_DIAR_SIDECAR": str(TALK.with_suffix(".diar.json")),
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
        shots = os.environ.get("E2E_SHOTS", "")
        run = subprocess.run(["node", str(SCRIPT), base, str(wav), shots], capture_output=True, text=True,
                             timeout=400, check=False)
        print(run.stderr)
        res = json.loads(run.stdout.strip().splitlines()[-1])
        failed = [s for s in res["steps"] if not s["ok"]]
        assert not failed, failed
        assert not res["problems"], res["problems"]
        assert not res["errors"], res["errors"]
        assert len(res["steps"]) >= 25
    finally:
        proc.terminate()
        proc.wait(timeout=10)
