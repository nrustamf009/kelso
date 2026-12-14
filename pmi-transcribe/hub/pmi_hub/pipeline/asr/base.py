"""`AsrEngine` interface and the shared VAD -> engine -> timestamp remap flow."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..audio import SAMPLE_RATE, load_wav_16k
from ..transcript import Transcript, Word
from ..vad import SpeechMap, keep_speech


@dataclass
class RawWord:
    text: str
    start: float
    end: float
    prob: float = 1.0


class AsrEngine(ABC):
    name: str = "base"
    model: str = ""

    @abstractmethod
    def transcribe_array(self, audio: np.ndarray, *, language: str, initial_prompt: str) -> list[RawWord]:
        """Transcribe float32 16 kHz mono audio. Return words with times relative to `audio`."""

    def transcribe_file(
        self, path: Path, *, language: str = "en", initial_prompt: str = "", use_vad: bool = True
    ) -> Transcript:
        audio = load_wav_16k(path)
        duration = len(audio) / SAMPLE_RATE
        t0 = time.monotonic()
        if use_vad:
            speech, smap = keep_speech(audio)
        else:
            speech, smap = audio, SpeechMap.identity(duration)
        raw = self.transcribe_array(speech, language=language, initial_prompt=initial_prompt) if len(speech) else []
        elapsed = time.monotonic() - t0
        words = []
        for w in raw:
            text = w.text.strip()
            if not text:
                continue
            words.append(Word(text=text, start=round(smap.to_original(w.start), 2),
                              end=round(smap.to_original(w.end), 2), prob=round(w.prob, 3)))
        words = drop_repetition_loops(words)
        return Transcript(
            words=words, language=language, duration=round(duration, 2),
            asr={"engine": self.name, "model": self.model, "seconds": round(elapsed, 2),
                 "rtf": round(elapsed / duration, 4) if duration else None, "vad": use_vad},
        )


def drop_repetition_loops(words: list[Word], max_repeats: int = 4, max_ngram: int = 6) -> list[Word]:
    """Remove Whisper hallucination loops: the same n-gram repeated more than `max_repeats` times in a row."""
    out = list(words)
    for n in range(1, max_ngram + 1):
        i = 0
        result: list[Word] = []
        while i < len(out):
            gram = [w.text.lower() for w in out[i:i + n]]
            reps = 1
            while gram and [w.text.lower() for w in out[i + reps * n:i + (reps + 1) * n]] == gram:
                reps += 1
            if len(gram) == n and reps > max_repeats:
                result.extend(out[i:i + n])  # keep one copy
                i += reps * n
            else:
                result.append(out[i])
                i += 1
        out = result
    return out


def build_initial_prompt(terms: list[str], speakers: list[str], max_chars: int = 600) -> str:
    """Whisper reads ~224 prompt tokens; keep the hint short and put speaker names first."""
    parts = []
    if speakers:
        parts.append("Speakers: " + ", ".join(speakers) + ".")
    if terms:
        parts.append("Glossary: " + ", ".join(terms) + ".")
    prompt = " ".join(parts)
    return prompt[:max_chars].rsplit(",", 1)[0] + "." if len(prompt) > max_chars else prompt
