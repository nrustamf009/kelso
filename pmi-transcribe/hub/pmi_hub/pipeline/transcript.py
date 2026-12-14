"""Canonical transcript model. Words carry the only timestamps the system trusts."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class Word:
    text: str  # as spoken, with attached punctuation, no leading space
    start: float
    end: float
    prob: float = 1.0
    speaker: str = ""  # raw diarization label, e.g. SPEAKER_00


@dataclass
class Segment:
    """A paragraph: consecutive words by one speaker."""

    speaker: str  # raw label
    start: float
    end: float
    word_start: int  # index into Transcript.words (inclusive)
    word_end: int  # exclusive
    text: str = ""


@dataclass
class Replacement:
    original: str
    replacement: str
    word_index: int
    start: float


@dataclass
class Transcript:
    words: list[Word] = field(default_factory=list)
    segments: list[Segment] = field(default_factory=list)
    language: str = "en"
    duration: float = 0.0
    replacements: list[Replacement] = field(default_factory=list)
    asr: dict[str, Any] = field(default_factory=dict)

    def text_of(self, i: int, j: int) -> str:
        return " ".join(w.text for w in self.words[i:j]).strip()

    @property
    def text(self) -> str:
        return self.text_of(0, len(self.words))

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "duration": self.duration,
            "asr": self.asr,
            "words": [asdict(w) for w in self.words],
            "segments": [asdict(s) for s in self.segments],
            "replacements": [asdict(r) for r in self.replacements],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Transcript:
        return cls(
            words=[Word(**w) for w in d.get("words", [])],
            segments=[Segment(**s) for s in d.get("segments", [])],
            language=d.get("language", "en"),
            duration=d.get("duration", 0.0),
            replacements=[Replacement(**r) for r in d.get("replacements", [])],
            asr=d.get("asr", {}),
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Transcript:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


def fmt_ts(seconds: float, *, srt: bool = False, vtt: bool = False) -> str:
    seconds = max(0.0, seconds)
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    if srt or vtt:
        ms = int(round((seconds - int(seconds)) * 1000))
        if ms == 1000:
            ms = 999
        sep = "," if srt else "."
        return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"
    return f"{h:02d}:{m:02d}:{s:02d}"
