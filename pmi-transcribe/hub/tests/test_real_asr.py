"""Real Whisper on the hub (not run in CI): `cd hub && uv run pytest -m real_asr`.

Downloads the model on first run (Hugging Face). Checks that the configured engine transcribes the synthetic fixture
with a sane word error rate. The fixture is espeak-ng speech, so WER is worse than on real voices.
"""

from __future__ import annotations

import os

import pytest
from rapidfuzz.distance import Levenshtein

from pmi_hub.pipeline.asr.engines import create_engine
from pmi_hub.verify.quotes import tokens

from .conftest import TALK

pytestmark = pytest.mark.real_asr


def test_real_whisper_on_fixture():
    engine = create_engine(os.environ.get("ASR_ENGINE", "auto"), os.environ.get("ASR_MODEL", "large-v3-turbo"))
    words = engine.transcribe_file(TALK, language="en", initial_prompt="PMBOK, WBS, RACI, earned value, PMI.").words
    ref = tokens(TALK.with_suffix(".truth.txt").read_text())
    hyp = tokens(" ".join(w.text for w in words))
    wer = Levenshtein.distance(ref, hyp) / len(ref)
    print(f"WER={wer:.3f} words={len(hyp)}")
    assert wer < 0.35
    assert words == sorted(words, key=lambda w: w.start)
