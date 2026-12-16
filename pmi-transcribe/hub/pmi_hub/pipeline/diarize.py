"""Speaker diarization.

pyannote `speaker-diarization-community-1` runs locally. Voice embeddings are never written to disk:
we read only the speaker turns and drop the pipeline output (embeddings included) right away.
"""

from __future__ import annotations

import gc
import json
import logging
import os
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

PYANNOTE_ATTRIBUTION = (
    "Speaker diarization by pyannote.audio (speaker-diarization-community-1, CC-BY-4.0), pyannoteAI."
)


@dataclass
class Turn:
    start: float
    end: float
    speaker: str


class DiarizationUnavailable(RuntimeError):
    pass


class Diarizer:
    name = "none"

    def diarize(self, wav: Path, *, num_speakers: int | None = None) -> list[Turn]:
        raise NotImplementedError


class SingleSpeakerDiarizer(Diarizer):
    """Diarization off: everything is SPEAKER_00 (single talk with one speaker)."""

    name = "off"

    def diarize(self, wav: Path, *, num_speakers: int | None = None) -> list[Turn]:
        return [Turn(0.0, 10**9, "SPEAKER_00")]


class SidecarDiarizer(Diarizer):
    """Tests and demos: speaker turns from `<audio>.diar.json` or `source.diar.json` next to it."""

    name = "sidecar"

    def diarize(self, wav: Path, *, num_speakers: int | None = None) -> list[Turn]:
        fallback = os.environ.get("FAKE_DIAR_SIDECAR")  # demo + browser tests
        for cand in (wav.with_suffix(".diar.json"), wav.parent / "source.diar.json", Path(fallback or "/nonexistent")):
            if cand.exists():
                return [Turn(float(s), float(e), str(sp)) for s, e, sp in json.loads(cand.read_text())["turns"]]
        return SingleSpeakerDiarizer().diarize(wav)


class PyannoteDiarizer(Diarizer):
    name = "pyannote"

    def __init__(self, model: str, token: str = "", device: str = "cpu"):
        try:
            import torch
            from pyannote.audio import Pipeline
        except ImportError as e:  # pragma: no cover - depends on optional extra
            raise DiarizationUnavailable(
                "pyannote.audio is not installed. Run `make setup` (without LITE=1)."
            ) from e
        try:
            self._pipe = Pipeline.from_pretrained(model, token=token or None)
        except Exception as e:  # pragma: no cover - network / gated model
            raise DiarizationUnavailable(
                f"Could not load {model}. Accept its conditions on Hugging Face and set HF_TOKEN once "
                f"(see docs/RUNBOOK.md). Cause: {e}"
            ) from e
        if self._pipe is None:  # pragma: no cover
            raise DiarizationUnavailable(f"Could not load {model}: check HF_TOKEN and model access.")
        if device != "cpu":
            try:
                self._pipe.to(torch.device(device))
            except Exception:  # pragma: no cover - MPS op coverage varies
                log.warning("diarization: device %s unavailable, using CPU", device)

    def diarize(self, wav: Path, *, num_speakers: int | None = None) -> list[Turn]:  # pragma: no cover
        kwargs = {"num_speakers": num_speakers} if num_speakers else {}
        output = self._pipe(str(wav), **kwargs)
        annotation = getattr(output, "exclusive_speaker_diarization", None) or getattr(
            output, "speaker_diarization", output
        )
        turns = [Turn(round(seg.start, 2), round(seg.end, 2), str(label))
                 for seg, _, label in annotation.itertracks(yield_label=True)]
        # Drop everything else the pipeline produced (incl. speaker embeddings): never persisted.
        del output, annotation
        gc.collect()
        return turns


def create_diarizer(mode: str, *, model: str, token: str, device: str, fake: bool = False) -> Diarizer:
    """mode: off | auto | on. `auto` falls back to single speaker when pyannote is unavailable."""
    if fake:
        return SidecarDiarizer()
    if mode == "off":
        return SingleSpeakerDiarizer()
    try:
        return PyannoteDiarizer(model, token, device)
    except DiarizationUnavailable:
        if mode == "on":
            raise
        log.warning("diarization unavailable; treating the recording as a single speaker")
        return SingleSpeakerDiarizer()


def save_turns(turns: list[Turn], path: Path) -> None:
    path.write_text(json.dumps({"turns": [asdict(t) for t in turns]}, indent=1))


def load_turns(path: Path) -> list[Turn]:
    return [Turn(**t) for t in json.loads(path.read_text())["turns"]]
