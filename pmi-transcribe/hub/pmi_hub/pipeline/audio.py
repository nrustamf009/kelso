"""ffmpeg helpers: assemble uploaded chunks, normalize to 16 kHz mono WAV, Opus archive."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000


class AudioError(RuntimeError):
    pass


def require_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise AudioError("ffmpeg not found. Install it: macOS `brew install ffmpeg`, Ubuntu `apt install ffmpeg`.")
    return exe


def _run(args: list[str]) -> None:
    proc = subprocess.run(args, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise AudioError(f"{args[0]} failed: {proc.stderr.strip()[-800:]}")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def probe_duration(path: Path) -> float:
    exe = shutil.which("ffprobe")
    if not exe:
        return 0.0
    proc = subprocess.run(
        [exe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=False,
    )
    try:
        return float(json.loads(proc.stdout)["format"]["duration"])
    except (KeyError, ValueError, json.JSONDecodeError):
        return 0.0


def assemble_chunks(chunks: list[Path], kind: str, out: Path) -> Path:
    """Join uploaded chunks in order.

    kind="stream": chunks are slices of one byte stream (browser MediaRecorder timeslice) -> concatenate bytes.
    kind="segments": each chunk is a standalone file (mobile app) -> ffmpeg concat, re-encoded to WAV.
    """
    if not chunks:
        raise AudioError("no chunks to assemble")
    out.parent.mkdir(parents=True, exist_ok=True)
    if kind == "stream":
        with out.open("wb") as dst:
            for c in chunks:
                with c.open("rb") as src:
                    shutil.copyfileobj(src, dst)
        return out
    ffmpeg = require_ffmpeg()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as lst:
        for c in chunks:
            lst.write(f"file '{c.resolve().as_posix()}'\n")
        list_path = Path(lst.name)
    try:
        # Decode every segment and concatenate as PCM: robust to per-file AAC priming offsets.
        _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
              "-i", str(list_path), "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out)])
    finally:
        list_path.unlink(missing_ok=True)
    return out


def normalize(src: Path, wav_out: Path) -> Path:
    """Any input -> 16 kHz mono 16-bit WAV with gentle loudness normalization."""
    ffmpeg = require_ffmpeg()
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn",
          "-af", "highpass=f=60,dynaudnorm=f=250:g=15", "-ac", "1", "-ar", str(SAMPLE_RATE),
          "-c:a", "pcm_s16le", str(wav_out)])
    return wav_out


def archive_opus(src: Path, out: Path, bitrate: str = "32k") -> Path:
    ffmpeg = require_ffmpeg()
    out.parent.mkdir(parents=True, exist_ok=True)
    _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1",
          "-c:a", "libopus", "-b:a", bitrate, "-application", "voip", str(out)])
    return out


def listen_copy(src: Path, out: Path) -> Path:
    """AAC copy for listening in the browser (iPhone Safari does not play every Ogg/Opus file). Cached."""
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    ffmpeg = require_ffmpeg()
    tmp = out.with_suffix(".tmp.m4a")
    _run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-vn", "-ac", "1",
          "-c:a", "aac", "-b:a", "48k", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
    return out


def load_wav_16k(path: Path) -> np.ndarray:
    """Decode to float32 mono 16 kHz (via ffmpeg, so any format works)."""
    ffmpeg = require_ffmpeg()
    proc = subprocess.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path), "-f", "s16le",
         "-ac", "1", "-ar", str(SAMPLE_RATE), "-"],
        capture_output=True, check=False,
    )
    if proc.returncode != 0:
        raise AudioError(proc.stderr.decode(errors="replace")[-800:])
    return np.frombuffer(proc.stdout, np.int16).astype(np.float32) / 32768.0
