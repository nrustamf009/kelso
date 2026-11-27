import sqlite3

import pytest

from clearway_gateway import AuditLog, Gateway, Tier, TierViolation, check_allowed, mask_pii


@pytest.mark.parametrize("tier", [Tier.PERSONAL, Tier.RESTRICTED])
@pytest.mark.parametrize("model", ["anthropic:claude-sonnet-4-5", "openai:gpt-5", "mistral:large"])
def test_tier2_and_3_never_reach_cloud(tier, model):
    with pytest.raises(TierViolation):
        check_allowed(tier, model)


@pytest.mark.parametrize("model", ["ollama:llama3.1", "llamafile:local", "extractive"])
@pytest.mark.parametrize("tier", list(Tier))
def test_local_models_allowed_for_every_tier(tier, model):
    check_allowed(tier, model)


def test_tier1_cloud_needs_admin_approval(monkeypatch):
    monkeypatch.delenv("CLEARWAY_TIER1_CLOUD", raising=False)
    with pytest.raises(TierViolation):
        check_allowed(Tier.INTERNAL, "anthropic:claude-x")
    monkeypatch.setenv("CLEARWAY_TIER1_CLOUD", "anthropic")
    check_allowed(Tier.INTERNAL, "anthropic:claude-x")
    with pytest.raises(TierViolation):
        check_allowed(Tier.PERSONAL, "anthropic:claude-x")


def test_gateway_refuses_before_calling_provider(tmp_path):
    gw = Gateway(AuditLog(tmp_path / "a.db"), model="anthropic:claude-x")
    with pytest.raises(TierViolation):
        gw.complete(system="s", user="Reporter J. Smith, badge 55312", tier=Tier.PERSONAL, actor="t", tool="x")


def test_audit_chain_verifies_and_detects_tampering(tmp_path):
    log = AuditLog(tmp_path / "a.db")
    for i in range(5):
        log.record(tool="search_sop", status="ok", input_text=f"q{i}", sources=[f"[RS-01 §{i}, v1]"])
    assert log.verify().ok and log.verify().events == 5
    with sqlite3.connect(log.path) as c:
        c.execute("UPDATE audit_event SET status='edited' WHERE seq=3")
    r = log.verify()
    assert not r.ok and r.first_bad_seq == 3


def test_audit_detects_deleted_row(tmp_path):
    log = AuditLog(tmp_path / "a.db")
    for i in range(4):
        log.record(tool="t", status="ok", input_text=str(i))
    with sqlite3.connect(log.path) as c:
        c.execute("DELETE FROM audit_event WHERE seq=2")
    assert not log.verify().ok


def test_mask_pii():
    r = mask_pii("Call +1 604 555 0199 or j.smith@example.com, badge 55312, aircraft C-FABC.")
    assert "555" not in r.text and "example.com" not in r.text and "55312" not in r.text and "C-FABC" not in r.text
    assert set(r.findings) == {"phone", "email", "staff_id", "aircraft_reg"}
    assert not mask_pii("Chocks on the nose wheel at stand 52.").changed


def test_anchor_detects_rebuilt_chain(tmp_path):
    """Someone with DB access rewrites history and recomputes every hash: chain verifies, anchor does not."""
    from clearway_gateway.audit import GENESIS, _canonical, sha

    db, anchors = tmp_path / "a.db", tmp_path / "anchors.jsonl"
    log = AuditLog(db)
    for i in range(3):
        log.record(tool="t", status="ok", input_text=str(i))
    log.anchor(anchors)
    with sqlite3.connect(db) as c:
        c.execute("UPDATE audit_event SET status='forged' WHERE seq=2")
        rows = c.execute("SELECT seq, ts, actor, tool, status, tier, model, input_hash, output_hash, sources, "
                         "approved_by, detail FROM audit_event ORDER BY seq").fetchall()
        prev = GENESIS
        for row in rows:
            keys = ("ts", "actor", "tool", "status", "tier", "model", "input_hash", "output_hash", "sources",
                    "approved_by", "detail")
            h = sha(prev + _canonical(dict(zip(keys, row[1:], strict=True))))
            c.execute("UPDATE audit_event SET prev_hash=?, hash=? WHERE seq=?", (prev, h, row[0]))
            prev = h
    assert log.verify().ok  # the forger rebuilt a consistent chain
    res = log.verify_anchors(anchors)
    assert not res["ok"] and res["mismatch_seq"] == 3
