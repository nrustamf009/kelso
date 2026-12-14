"""Quote verification by code, not by the model.

A quote is `verified` only if, after normalization (case, punctuation, whitespace, Unicode), its words
appear contiguously in the transcript. The published text is then the transcript's own words, and the
timestamps come from those words. Near matches (rapidfuzz >= 95) are `needs_review`; the rest are rejected.
Quotes from "Audience" segments are always rejected: audience remarks are published only as paraphrases.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from rapidfuzz import fuzz

from ..pipeline.export import label
from ..pipeline.merge import AUDIENCE
from ..pipeline.transcript import Transcript

NEAR_MATCH_MIN = 95.0
MIN_TOKENS = 4
_TOKEN = re.compile(r"[\w']+")
_TRANS = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "“": '"', "”": '"', "–": "-", "—": "-"})


def tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).translate(_TRANS).lower()
    return [t.strip("'") for t in _TOKEN.findall(text) if t.strip("'")]


@dataclass
class QuoteCheck:
    candidate: str
    check: str  # verified | needs_review | rejected
    reason: str = ""
    text: str = ""  # transcript words for verified/needs_review
    speaker: str = ""
    start: float | None = None
    end: float | None = None
    word_start: int | None = None
    word_end: int | None = None
    score: float = 0.0


class TranscriptIndex:
    def __init__(self, tr: Transcript):
        self.tr = tr
        self.toks: list[str] = []
        self.tok_word: list[int] = []
        for wi, w in enumerate(tr.words):
            for t in tokens(w.text):
                self.toks.append(t)
                self.tok_word.append(wi)
        # joined string with char offset -> token index, for fuzzy alignment
        self.joined = " ".join(self.toks)
        self.char_tok: list[int] = []
        for ti, t in enumerate(self.toks):
            self.char_tok.extend([ti] * (len(t) + 1))

    def find_exact(self, q: list[str]) -> int | None:
        n = len(q)
        first = q[0]
        for i in range(len(self.toks) - n + 1):
            if self.toks[i] == first and self.toks[i:i + n] == q:
                return i
        return None

    def find_near(self, q: list[str]) -> tuple[float, int, int] | None:
        """Best token window (length n-2..n+2) around the region found by a fast character alignment."""
        qs = " ".join(q)
        if not self.joined or len(qs) > len(self.joined):
            return None
        al = fuzz.partial_ratio_alignment(qs, self.joined)
        if al is None or al.score < NEAR_MATCH_MIN - 10:
            return None
        n = len(q)
        center = self.char_tok[min(al.dest_start, len(self.char_tok) - 1)]
        best: tuple[float, int, int] | None = None
        for start in range(max(0, center - n), min(len(self.toks), center + n + 1)):
            for length in range(max(1, n - 2), n + 3):
                if start + length > len(self.toks):
                    break
                score = fuzz.ratio(qs, " ".join(self.toks[start:start + length]))
                if best is None or score > best[0]:
                    best = (score, start, start + length)
        return best


def _words_range(idx: TranscriptIndex, t0: int, t1: int) -> tuple[int, int]:
    return idx.tok_word[t0], idx.tok_word[t1 - 1] + 1


def check_quote(idx: TranscriptIndex, candidate: str, speaker_map: dict[str, str]) -> QuoteCheck:
    q = tokens(candidate)
    if len(q) < MIN_TOKENS:
        return QuoteCheck(candidate, "rejected", "too short")
    pos = idx.find_exact(q)
    if pos is not None:
        w0, w1 = _words_range(idx, pos, pos + len(q))
        check, score = "verified", 100.0
    else:
        near = idx.find_near(q)
        if near is None or near[0] < NEAR_MATCH_MIN:
            return QuoteCheck(candidate, "rejected", "not found in transcript", score=near[0] if near else 0.0)
        score, t0, t1 = near
        w0, w1 = _words_range(idx, t0, t1)
        check = "needs_review"
    words = idx.tr.words[w0:w1]
    labels = {label(w.speaker, speaker_map) for w in words}
    if AUDIENCE in labels:
        return QuoteCheck(candidate, "rejected", "audience remark (paraphrase only)")
    if len(labels) > 1:
        return QuoteCheck(candidate, "rejected", "spans several speakers")
    return QuoteCheck(
        candidate=candidate, check=check, reason="" if check == "verified" else f"near match {score:.0f}",
        text=idx.tr.text_of(w0, w1), speaker=labels.pop() if labels else "", start=words[0].start,
        end=words[-1].end, word_start=w0, word_end=w1, score=round(score, 1),
    )


def verify_quotes(tr: Transcript, candidates: list[str], speaker_map: dict[str, str],
                  limit: int = 10) -> list[QuoteCheck]:
    idx = TranscriptIndex(tr)
    out: list[QuoteCheck] = []
    seen: set[tuple[int, int]] = set()
    for c in candidates:
        res = check_quote(idx, c, speaker_map)
        if res.word_start is not None:
            key = (res.word_start, res.word_end or 0)
            if key in seen:
                continue
            seen.add(key)
        out.append(res)
    kept = [r for r in out if r.check != "rejected"][:limit]
    return kept + [r for r in out if r.check == "rejected"]


def is_publishable(tr: Transcript, text: str, word_start: int | None, word_end: int | None,
                   speaker_map: dict[str, str]) -> bool:
    """Final gate before anything leaves the hub as approved: exact, non-audience, same words."""
    if word_start is None or word_end is None:
        return False
    if tokens(tr.text_of(word_start, word_end)) != tokens(text):
        return False
    res = check_quote(TranscriptIndex(tr), text, speaker_map)
    return res.check == "verified"
