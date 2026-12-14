"""Exports: canonical JSON, Markdown, SRT, VTT."""

from __future__ import annotations

from pathlib import Path

from .transcript import Transcript, fmt_ts

CUE_MAX_S = 6.0
CUE_MAX_CHARS = 84


def label(raw: str, speaker_map: dict[str, str]) -> str:
    return speaker_map.get(raw, raw or "Speaker")


def to_markdown(tr: Transcript, *, title: str, meta: dict[str, str], speaker_map: dict[str, str]) -> str:
    lines = [f"# {title}", ""]
    for k, v in meta.items():
        lines.append(f"- **{k}:** {v}")
    lines += ["", "## Transcript", ""]
    for s in tr.segments:
        lines.append(f"**{label(s.speaker, speaker_map)}** [{fmt_ts(s.start)}] {s.text}")
        lines.append("")
    if tr.replacements:
        lines += ["## Glossary corrections", ""]
        for r in tr.replacements:
            lines.append(f"- [{fmt_ts(r.start)}] {r.original} → {r.replacement}")
    return "\n".join(lines).rstrip() + "\n"


def _cues(tr: Transcript, speaker_map: dict[str, str]) -> list[tuple[float, float, str]]:
    cues: list[tuple[float, float, str]] = []
    for s in tr.segments:
        who = label(s.speaker, speaker_map)
        buf: list[str] = []
        c_start = None
        c_end = 0.0
        for w in tr.words[s.word_start:s.word_end]:
            if c_start is None:
                c_start = w.start
            text_len = len(" ".join(buf + [w.text]))
            if buf and (w.end - c_start > CUE_MAX_S or text_len > CUE_MAX_CHARS):
                cues.append((c_start, c_end, " ".join(buf)))
                buf, c_start = [], w.start
            buf.append(w.text)
            c_end = w.end
        if buf and c_start is not None:
            cues.append((c_start, c_end, " ".join(buf)))
        # prefix the first cue of each paragraph with the speaker
        for idx in range(len(cues) - 1, -1, -1):
            if cues[idx][0] == s.start:
                st, en, tx = cues[idx]
                cues[idx] = (st, en, f"[{who}] {tx}")
                break
    return cues


def to_srt(tr: Transcript, speaker_map: dict[str, str]) -> str:
    out = []
    for n, (st, en, tx) in enumerate(_cues(tr, speaker_map), 1):
        out.append(f"{n}\n{fmt_ts(st, srt=True)} --> {fmt_ts(en, srt=True)}\n{tx}\n")
    return "\n".join(out)


def to_vtt(tr: Transcript, speaker_map: dict[str, str]) -> str:
    out = ["WEBVTT", ""]
    for st, en, tx in _cues(tr, speaker_map):
        out.append(f"{fmt_ts(st, vtt=True)} --> {fmt_ts(en, vtt=True)}\n{tx}\n")
    return "\n".join(out)


def write_all(tr: Transcript, out_dir: Path, *, stem: str, title: str, meta: dict[str, str],
              speaker_map: dict[str, str]) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": out_dir / f"{stem}.json",
        "md": out_dir / f"{stem}.md",
        "srt": out_dir / f"{stem}.srt",
        "vtt": out_dir / f"{stem}.vtt",
    }
    tr.save(paths["json"])
    paths["md"].write_text(to_markdown(tr, title=title, meta=meta, speaker_map=speaker_map), encoding="utf-8")
    paths["srt"].write_text(to_srt(tr, speaker_map), encoding="utf-8")
    paths["vtt"].write_text(to_vtt(tr, speaker_map), encoding="utf-8")
    return paths
