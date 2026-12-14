"""Generate synthetic audio fixtures (DEMO - synthetic content, fictional people).

Needs `espeak-ng` (Linux: apt install espeak-ng) or macOS `say`, plus ffmpeg.
Writes, for each fixture:
  <name>.m4a            AAC 48 kHz mono, like the recorder app
  <name>.asr.json       what a Whisper run might plausibly output (with PMI-term mistakes) + word times,
                        used by the `fake` ASR engine in tests
  <name>.diar.json      speaker turns
  <name>.truth.txt      reference text for WER

Usage: python make_fixtures.py [out_dir]
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# (voice id, speaker label, reference text, what ASR "heard")
TALK = [
    ("mod", "SPEAKER_01",
     "Good morning everyone. Please welcome our keynote speaker, Avery Lindqvist.",
     "Good morning everyone. Please welcome our keynote speaker, Avery Lindqvist."),
    ("spk", "SPEAKER_00",
     "Thank you. Today I want to talk about the PMBOK Guide and how hybrid teams deliver value.",
     "Thank you. Today I want to talk about the PM Bok guide and how hybrid teams deliver value."),
    ("spk", "SPEAKER_00",
     "A good WBS is the backbone of every plan. Start small, and keep the critical path visible to everyone.",
     "A good W B S is the backbone of every plan. Start small, and keep the critical pass visible to everyone."),
    ("spk", "SPEAKER_00",
     "Earned value tells you the truth about a project before the status report does.",
     "Earned valley tells you the truth about a project before the status report does."),
    ("spk", "SPEAKER_00",
     "If you hold a PMP, every talk like this one earns you PDUs, so keep your certificate.",
     "If you hold a P M P, every talk like this one earns you PDU's, so keep your certificate."),
    ("aud", "SPEAKER_02",
     "Hi, I am Pat from Contoso. How do you run a RACI chart with volunteers who change every month?",
     "Hi, I am Pat from Contoso. How do you run a racy chart with volunteers who change every month?"),
    ("spk", "SPEAKER_00",
     "Great question. Review the RACI chart at every handover, and make one person accountable for each deliverable.",
     "Great question. Review the racy chart at every handover, and make one person accountable for each deliverable."),
]

ESPEAK_VOICES = {"spk": "en-us+m3", "mod": "en-gb+f3", "aud": "en-us+m7"}
SAY_VOICES = {"spk": "Alex", "mod": "Samantha", "aud": "Daniel"}
GAP_S = 0.8


def synth(voice: str, text: str, out_wav: Path) -> None:
    if shutil.which("espeak-ng"):
        subprocess.run(["espeak-ng", "-v", ESPEAK_VOICES[voice], "-s", "165", "-w", str(out_wav), text], check=True)
    elif shutil.which("say"):
        aiff = out_wav.with_suffix(".aiff")
        subprocess.run(["say", "-v", SAY_VOICES[voice], "-o", str(aiff), text], check=True)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), str(out_wav)], check=True)
    else:
        raise SystemExit("Need espeak-ng (apt install espeak-ng) or macOS `say`.")


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                          str(path)], capture_output=True, text=True, check=True)
    return float(out.stdout.strip())


def build(out_dir: Path, name: str = "talk_two_voices", utterances=TALK, repeat: int = 1) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    words: list[list] = []
    turns: list[list] = []
    truth: list[str] = []
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        parts: list[Path] = []
        silence = tdp / "gap.wav"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                        "anullsrc=r=48000:cl=mono", "-t", str(GAP_S), "-c:a", "pcm_s16le", str(silence)], check=True)
        t = 0.0
        for r in range(repeat):
            for i, (voice, label, ref, heard) in enumerate(utterances):
                raw = tdp / f"u{r}_{i}.wav"
                synth(voice, ref, raw)
                norm = tdp / f"n{r}_{i}.wav"
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-ac", "1", "-ar", "48000",
                                "-c:a", "pcm_s16le", str(norm)], check=True)
                d = duration(norm)
                toks = heard.split()
                step = d / max(len(toks), 1)
                for k, tok in enumerate(toks):
                    words.append([tok, round(t + k * step, 2), round(t + (k + 1) * step - 0.02, 2)])
                turns.append([round(t, 2), round(t + d, 2), label])
                truth.append(ref)
                parts.append(norm)
                parts.append(silence)
                t += d + GAP_S
        lst = tdp / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        audio = out_dir / f"{name}.m4a"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst),
                        "-ac", "1", "-ar", "48000", "-c:a", "aac", "-b:a", "64k", str(audio)], check=True)
    (out_dir / f"{name}.asr.json").write_text(json.dumps({"words": words}))
    (out_dir / f"{name}.diar.json").write_text(json.dumps({"turns": turns}))
    (out_dir / f"{name}.truth.txt").write_text("\n".join(truth) + "\n")
    return audio


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
    print(build(out))
