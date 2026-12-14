from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from pmi_hub.context import build_context, set_context
from pmi_hub.db.engine import dispose_engines
from pmi_hub.llm.client import FakeLlm
from pmi_hub.settings import PROJECT_ROOT, Settings
from pmi_hub.storage.factory import reset_storage_cache

FIXTURES = Path(__file__).parent / "fixtures"
TALK = FIXTURES / "talk_two_voices.m4a"


def make_settings(tmp: Path, **env: str) -> Settings:
    cfg = tmp / "config"
    if not cfg.exists():
        shutil.copytree(PROJECT_ROOT / "config", cfg)
    base = {
        "HUB_DATA_DIR": str(tmp / "data"), "HUB_CONFIG_DIR": str(cfg), "ASR_ENGINE": "fake",
        "LLM_BACKEND": "fake", "STORAGE_BACKEND": "local", "HUB_RUN_WORKERS": "false",
        "HUB_SECRET_KEY": "test-secret", "HUB_ADMIN_PASSWORD": "admin-pass",
        "HUB_BASE_URL": "http://testserver", "DIARIZATION": "auto",
    }
    base.update(env)
    return Settings(_env_file=None, **base)


def default_llm(user: str, schema: dict) -> dict:
    """A well-behaved fake LLM: quotes copied from the transcript (one exact, one paraphrased, one invented)."""
    if "notes" in json.dumps(schema.get("properties", {})) and "summary" not in schema.get("properties", {}):
        return {"notes": ["Point one.", "Point two."], "quotes": [], "audience_questions": []}
    out = {
        "summary": ["The speaker explained how hybrid teams deliver value.", "They covered WBS and earned value."],
        "takeaways": ["Keep the WBS small.", "Watch the critical path.", "Use earned value.",
                      "Collect PDUs.", "Review the RACI chart at handovers."],
        "quotes": [
            {"text": "A good WBS is the backbone of every plan.", "segment_id": 1},
            {"text": "Start small and keep the critical path visible to everybody.", "segment_id": 1},
            {"text": "Project managers are the heroes of every company.", "segment_id": 1},
            {"text": "How do you run a RACI chart with volunteers who change every month?", "segment_id": 2},
        ],
        "audience_questions": [{"segment_id": 2, "paraphrase": "How to keep a RACI chart current when volunteers rotate."}],
    }
    if "reduce" in user or "notes taken from all parts" in user:
        return {"summary": out["summary"], "takeaways": out["takeaways"]}
    return out


@pytest.fixture
def ctx(tmp_path):
    settings = make_settings(tmp_path)
    c = build_context(settings, fake_diarization=True)
    c.set_llm(FakeLlm(default_llm))
    set_context(c)
    yield c
    set_context(None)
    reset_storage_cache()
    dispose_engines()


@pytest.fixture
def talk(tmp_path) -> Path:
    """Copy of the two-voice fixture with its sidecars, named with a schedule timestamp (Room A 09:00)."""
    dst = tmp_path / "in" / "2027-03-12_0905_roomA.m4a"
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(TALK, dst)
    for side in (".asr.json", ".diar.json"):
        shutil.copyfile(TALK.with_suffix(side), dst.with_suffix(side))
    return dst


def make_long_fixture(dst: Path, minutes: float = 10.0) -> Path:
    """Loop the short fixture to `minutes` (ffmpeg), shifting the sidecar times."""
    base_d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                   str(TALK)], capture_output=True, text=True, check=True).stdout)
    n = int(minutes * 60 // base_d) + 1
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-stream_loop", str(n - 1), "-i", str(TALK), "-c", "copy",
                    str(dst)], check=True)
    asr = json.loads(TALK.with_suffix(".asr.json").read_text())["words"]
    diar = json.loads(TALK.with_suffix(".diar.json").read_text())["turns"]
    words, turns = [], []
    for k in range(n):
        off = k * base_d
        words += [[w, round(s + off, 2), round(e + off, 2)] for w, s, e in asr]
        turns += [[round(s + off, 2), round(e + off, 2), sp] for s, e, sp in diar]
    dst.with_suffix(".asr.json").write_text(json.dumps({"words": words}))
    dst.with_suffix(".diar.json").write_text(json.dumps({"turns": turns}))
    return dst
