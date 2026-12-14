"""Stage 5: web recorder page (no browser). The browser scenario is in test_stage5_recorder_e2e.py."""

from __future__ import annotations

import re

from .test_stage4_hub_api import client, pair_device  # noqa: F401  (fixture re-use)


def test_recorder_page_has_no_inline_script_and_no_secrets(client):  # noqa: F811
    r = client.get("/recorder?pair=ABCD2345")
    assert r.status_code == 200
    html = r.text
    assert 'data-pair="ABCD2345"' in html
    assert '<script src="/static/recorder.js"' in html
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "CSP forbids inline scripts"
    assert "microphone=(self)" in r.headers["permissions-policy"]
    js = client.get("/static/recorder.js").text
    for bad in ("client_secret", "HF_TOKEN", "service_account", "googleapis"):
        assert bad not in js


def test_recorder_pair_param_is_escaped(client):  # noqa: F811
    r = client.get('/recorder?pair="><script>alert(1)</script>')
    assert "<script>alert(1)" not in r.text


def test_device_me_gives_timezone_and_own_room_only(client):  # noqa: F811
    tok = pair_device(client, "B")
    me = client.get("/api/device/me", headers={"Authorization": f"Bearer {tok}"}).json()
    assert me["room_name"] == "Room B" and me["timezone"] == "America/Vancouver"
    assert me["schedule"] and all(k["key"].startswith("B|") for k in me["schedule"])
    assert {"recording_allowed", "consent_recording"} <= set(me["schedule"][0])
