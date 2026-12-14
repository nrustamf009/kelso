"""Merge Whisper words with diarization turns; build paragraphs; map raw labels to names."""

from __future__ import annotations

from collections import defaultdict

from .diarize import Turn
from .transcript import Segment, Transcript

MODERATOR = "Moderator"
AUDIENCE = "Audience"
PARAGRAPH_PAUSE_S = 2.0
PARAGRAPH_MAX_WORDS = 120


def assign_speakers(tr: Transcript, turns: list[Turn]) -> None:
    """Each word gets the speaker whose turn overlaps it most (nearest turn if none overlaps)."""
    if not turns:
        for w in tr.words:
            w.speaker = "SPEAKER_00"
        return
    turns = sorted(turns, key=lambda t: t.start)
    j = 0
    for w in tr.words:
        while j < len(turns) - 1 and turns[j].end < w.start:
            j += 1
        best, best_ov = None, 0.0
        for t in turns[max(0, j - 2): j + 4]:
            ov = min(w.end, t.end) - max(w.start, t.start)
            if ov > best_ov:
                best, best_ov = t, ov
        if best is None:
            mid = (w.start + w.end) / 2
            best = min(turns, key=lambda t: min(abs(mid - t.start), abs(mid - t.end)))
        w.speaker = best.speaker


def build_segments(tr: Transcript) -> None:
    segs: list[Segment] = []
    start_i = 0
    for i in range(1, len(tr.words) + 1):
        end_here = i == len(tr.words)
        if not end_here:
            prev, cur = tr.words[i - 1], tr.words[i]
            ends_sentence = prev.text[-1:] in ".?!"
            end_here = (
                cur.speaker != prev.speaker
                or (cur.start - prev.end) > PARAGRAPH_PAUSE_S
                or (i - start_i >= PARAGRAPH_MAX_WORDS and ends_sentence)
            )
        if end_here and i > start_i:
            first, last = tr.words[start_i], tr.words[i - 1]
            segs.append(Segment(speaker=first.speaker, start=first.start, end=last.end,
                                word_start=start_i, word_end=i, text=tr.text_of(start_i, i)))
            start_i = i
    tr.segments = segs


def speaking_time(tr: Transcript) -> dict[str, float]:
    total: dict[str, float] = defaultdict(float)
    for s in tr.segments:
        total[s.speaker] += s.end - s.start
    return dict(total)


def default_speaker_map(tr: Transcript, speakers: list[str]) -> dict[str, str]:
    """Dominant voice -> scheduled speaker(s); first other substantial voice -> Moderator; rest -> Audience.

    Editors can reassign any label in the hub. With several scheduled speakers (panels) the top N voices
    are labelled in order of speaking time, which the editor must confirm.
    """
    times = speaking_time(tr)
    if not times:
        return {}
    ranked = sorted(times, key=lambda k: times[k], reverse=True)
    total = sum(times.values()) or 1.0
    mapping: dict[str, str] = {}
    names = speakers or ["Speaker"]
    for label, name in zip(ranked, names, strict=False):
        mapping[label] = name
    rest = [label for label in ranked if label not in mapping]
    first_order = [s.speaker for s in tr.segments]
    moderator_given = False
    for label in sorted(rest, key=lambda lb: first_order.index(lb)):
        if not moderator_given and times[label] / total >= 0.05 and first_order.index(label) == 0:
            mapping[label] = MODERATOR
            moderator_given = True
        else:
            mapping[label] = AUDIENCE
    return mapping


def merge(tr: Transcript, turns: list[Turn]) -> Transcript:
    assign_speakers(tr, turns)
    build_segments(tr)
    return tr
