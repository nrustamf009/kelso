"""Stage 11: the DEMO hub opens without signing in, and that can never happen on a hub with real engines."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from pmi_hub.api.app import app
from pmi_hub.demo import seed


def test_demo_opens_without_sign_in(ctx, monkeypatch):
    monkeypatch.setattr(ctx.settings, "open_demo", True)
    seed(ctx)
    with TestClient(app(ctx)) as c:
        home = c.get("/")
        assert home.status_code == 200 and "Overview" in home.text and "no sign-in" in home.text
        assert "Log out" not in home.text
        r = c.get("/login", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/"
        for path in ("/sessions", "/sessions/1", "/admin", "/admin/rooms", "/admin/hub", "/admin/audit"):
            assert c.get(path).status_code == 200, path
        # a visitor can try the review flow; it is audited as the demo visitor
        page = c.get("/sessions/1").text
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        qid = re.search(r'/quotes/(\d+)/approve', page).group(1)
        r = c.post(f"/sessions/1/quotes/{qid}/approve", headers={"X-CSRF-Token": csrf, "HX-Request": "true"})
        assert r.status_code == 200 and "Approved" in r.text
        assert "demo.visitor@example.org" in c.get("/admin/audit").text


def test_real_hub_still_needs_sign_in(ctx):
    with TestClient(app(ctx)) as c:
        r = c.get("/", follow_redirects=False)
        assert r.status_code in (302, 303) and r.headers["location"].endswith("/login")


@pytest.mark.parametrize("field,value,name", [
    ("asr_engine", "faster", "ASR_ENGINE"), ("llm_backend", "ollama", "LLM_BACKEND"),
    ("storage_backend", "google_drive", "STORAGE_BACKEND"), ("paid_fallback_enabled", True, "PAID_FALLBACK_ENABLED"),
])
def test_open_access_is_refused_with_real_engines(ctx, monkeypatch, field, value, name):
    monkeypatch.setattr(ctx.settings, "open_demo", True)
    monkeypatch.setattr(ctx.settings, field, value)
    with pytest.raises(RuntimeError, match=name):
        app(ctx)
