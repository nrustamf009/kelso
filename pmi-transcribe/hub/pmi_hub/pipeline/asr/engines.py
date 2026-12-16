"""Concrete ASR engines and automatic selection by hardware."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np

from ...hardware import Hardware, detect
from .base import AsrEngine, RawWord

MLX_REPOS = {
    "large-v3-turbo": "mlx-community/whisper-large-v3-turbo",
    "large-v3": "mlx-community/whisper-large-v3-mlx",
    "medium.en": "mlx-community/whisper-medium.en-mlx",
    "small.en": "mlx-community/whisper-small.en-mlx",
    "distil-large-v3": "mlx-community/distil-whisper-large-v3",
}


class FasterWhisperEngine(AsrEngine):
    """faster-whisper (CTranslate2): CUDA float16 on NVIDIA, int8 on CPU."""

    name = "faster-whisper"

    def __init__(self, model: str = "large-v3-turbo", device: str = "cpu", compute_type: str = "int8"):
        from faster_whisper import WhisperModel

        self.model = model
        self._m = WhisperModel(model, device=device, compute_type=compute_type)

    def transcribe_array(self, audio: np.ndarray, *, language: str, initial_prompt: str) -> list[RawWord]:
        segments, _info = self._m.transcribe(
            audio, language=language, initial_prompt=initial_prompt or None, word_timestamps=True,
            vad_filter=False, beam_size=5, condition_on_previous_text=False,
        )
        out: list[RawWord] = []
        for seg in segments:
            for w in seg.words or []:
                out.append(RawWord(w.word, w.start, w.end, w.probability))
        return out


class MlxWhisperEngine(AsrEngine):
    """mlx-whisper on Apple Silicon (Metal)."""

    name = "mlx-whisper"

    def __init__(self, model: str = "large-v3-turbo"):
        import mlx_whisper  # noqa: F401 - fail early if missing

        self.model = model
        self._repo = MLX_REPOS.get(model, model)

    def transcribe_array(self, audio: np.ndarray, *, language: str, initial_prompt: str) -> list[RawWord]:
        import mlx_whisper

        result = mlx_whisper.transcribe(
            audio, path_or_hf_repo=self._repo, language=language, initial_prompt=initial_prompt or None,
            word_timestamps=True, condition_on_previous_text=False,
        )
        out: list[RawWord] = []
        for seg in result.get("segments", []):
            for w in seg.get("words", []):
                out.append(RawWord(w["word"], float(w["start"]), float(w["end"]), float(w.get("probability", 1))))
        return out


class FakeAsrEngine(AsrEngine):
    """Test/demo engine: returns words from a sidecar `<audio>.asr.json` ({"words": [[text, start, end], ...]}).

    It ignores audio content, so the pipeline (VAD mapping excluded) can be tested without model weights.
    """

    name = "fake"
    model = "sidecar"

    def __init__(self) -> None:
        self._sidecar: Path | None = None

    def transcribe_file(self, path: Path, *, language: str = "en", initial_prompt: str = "", use_vad: bool = True):
        from ..audio import probe_duration
        from ..transcript import Transcript, Word

        sidecar = find_sidecar(path)
        data = json.loads(sidecar.read_text()) if sidecar else {"words": []}
        words = [Word(text=t, start=float(s), end=float(e)) for t, s, e in data["words"]]
        dur = probe_duration(path) or (words[-1].end if words else 0.0)
        return Transcript(words=words, language=language, duration=round(dur, 2),
                          asr={"engine": self.name, "model": self.model, "seconds": 0.0, "rtf": 0.0, "vad": False})

    def transcribe_array(self, audio: np.ndarray, *, language: str, initial_prompt: str) -> list[RawWord]:
        return []


def find_sidecar(path: Path) -> Path | None:
    """Sidecar next to the audio, or registered for the original upload (see pipeline.runner)."""
    for cand in (path.with_suffix(path.suffix + ".asr.json"), path.with_suffix(".asr.json"),
                 path.parent / "source.asr.json"):
        if cand.exists():
            return cand
    fallback = os.environ.get("FAKE_ASR_SIDECAR")  # demo + browser tests: any recording gets these words
    return Path(fallback) if fallback and Path(fallback).exists() else None


def create_engine(name: str = "auto", model: str = "large-v3-turbo", compute_type: str = "auto",
                  hw: Hardware | None = None) -> AsrEngine:
    hw = hw or detect()
    if name == "auto":
        name = hw.asr_engine
    if name == "fake":
        return FakeAsrEngine()
    if name == "mlx":
        try:
            return MlxWhisperEngine(model)
        except ImportError:
            name = "faster"  # fall through: e.g. Intel Mac
    if name == "faster":
        ct = hw.asr_compute_type if compute_type == "auto" else compute_type
        return FasterWhisperEngine(model, device=hw.asr_device, compute_type=ct)
    raise ValueError(f"Unknown ASR engine {name!r}")
