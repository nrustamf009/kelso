"""Stage 10: one hub address, many people at once.

Twelve browsers (half phones, half laptops) sign in to the DEMO hub at the same time, open every main page, and
approve or undo the same quotes in parallel while the live board stays connected. Nothing may fail, pages must
stay quick, and the audit log's hash chain must still verify. See tests/e2e/many_people_e2e.cjs.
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

from .test_stage5_recorder_e2e import _free_port, _playwright_ok

pytestmark = pytest.mark.e2e
SCRIPT = Path(__file__).parent / "e2e" / "many_people_e2e.cjs"


@pytest.mark.skipif(not _playwright_ok(), reason="needs Node + Playwright")
def test_many_people_on_one_link(tmp_path):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    env = dict(os.environ)
    env.update({"HUB_SECRET_KEY": "test-secret", "HUB_ADMIN_PASSWORD": "demo", "HUB_BASE_URL": base,
                "HUB_HOST": "127.0.0.1", "INBOX_POLL_SECONDS": "3600"})
    cli = Path(sys.executable).parent / "pmi-transcribe"
    proc = subprocess.Popen([str(cli), "demo", "--dir", str(tmp_path / "demo"), "--port", str(port)], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            try:
                if httpx.get(f"{base}/healthz", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.2)
        run = subprocess.run(["node", str(SCRIPT), base, "12", "demo"], capture_output=True, text=True,
                             timeout=300, check=False)
        print(run.stderr)
        res = json.loads(run.stdout.strip().splitlines()[-1])
        print(res)
        assert not res["errors"], res["errors"]
        assert res["pages"] == 12 * 6
        assert res["p95_ms"] < 3000, res
        assert res["chain_ok"]
    finally:
        proc.terminate()
        proc.wait(timeout=10)
