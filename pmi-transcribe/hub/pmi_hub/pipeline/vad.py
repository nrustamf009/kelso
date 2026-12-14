"""Silero VAD (the ONNX model bundled with faster-whisper; no torch needed).

We cut silence before ASR so Whisper does not hallucinate on long pauses, then map timestamps back.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .audio import SAMPLE_RATE


@dataclass
class SpeechMap:
    """Maps times in the speech-only audio back to times in the original audio."""

    # (speech_start, speech_end, original_start) for each kept region, in seconds
    regions: list[tuple[float, float, float]]

    def to_original(self, t: float) -> float:
        if not self.regions:
            return t
        for s0, s1, o0 in self.regions:
            if t <= s1:
                return o0 + max(0.0, t - s0)
        s0, _s1, o0 = self.regions[-1]
        return o0 + (t - s0)

    @classmethod
    def identity(cls, duration: float) -> SpeechMap:
        return cls([(0.0, duration, 0.0)])


def speech_timestamps(audio: np.ndarray, min_silence_ms: int = 1000, pad_ms: int = 300) -> list[dict]:
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    opts = VadOptions(min_silence_duration_ms=min_silence_ms, speech_pad_ms=pad_ms, threshold=0.5)
    return get_speech_timestamps(audio, opts, sampling_rate=SAMPLE_RATE)


def keep_speech(audio: np.ndarray, chunks: list[dict] | None = None) -> tuple[np.ndarray, SpeechMap]:
    """Return speech-only audio and the time map. `chunks` are sample ranges [{start, end}]."""
    if chunks is None:
        chunks = speech_timestamps(audio)
    if not chunks:
        return np.zeros(0, dtype=np.float32), SpeechMap([])
    parts: list[np.ndarray] = []
    regions: list[tuple[float, float, float]] = []
    pos = 0
    for c in chunks:
        seg = audio[c["start"]:c["end"]]
        s0 = pos / SAMPLE_RATE
        pos += len(seg)
        regions.append((s0, pos / SAMPLE_RATE, c["start"] / SAMPLE_RATE))
        parts.append(seg)
    return np.concatenate(parts).astype(np.float32), SpeechMap(regions)
