"""Benchmark ASR models on YOUR recordings: speed (RTF) and accuracy (WER, PMI-term and name accuracy).

Usage (from the project root):
    make bench FILES="rec1.m4a rec2.m4a"
    cd hub && uv run python ../scripts/bench_asr.py rec1.m4a --models large-v3-turbo,large-v3,distil-large-v3

For WER put a reference transcript next to each file: `rec1.truth.txt` (plain text, what was really said).
Without it only speed is measured. Results: printed table + appended to data/bench/results.jsonl.

RTF = processing time / audio duration (0.1 = ten times faster than real time). Lower is better.
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from rapidfuzz.distance import Levenshtein

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))

from pmi_hub.config import load_event  # noqa: E402
from pmi_hub.hardware import detect  # noqa: E402
from pmi_hub.pipeline import audio  # noqa: E402
from pmi_hub.pipeline.asr.base import build_initial_prompt  # noqa: E402
from pmi_hub.pipeline.asr.engines import create_engine  # noqa: E402
from pmi_hub.pipeline.glossary import apply_glossary  # noqa: E402
from pmi_hub.settings import PROJECT_ROOT  # noqa: E402
from pmi_hub.verify.quotes import tokens  # noqa: E402

DEFAULT_MODELS = "large-v3-turbo,distil-large-v3,large-v3"


def wer(ref: str, hyp: str) -> float:
    r, h = tokens(ref), tokens(hyp)
    if not r:
        return 0.0
    return Levenshtein.distance(r, h) / len(r)


def term_accuracy(ref: str, hyp: str, terms: list[str]) -> tuple[int, int]:
    """How many glossary-term occurrences in the reference also occur in the hypothesis (bag of words)."""
    ref_l, hyp_l = " ".join(tokens(ref)), " ".join(tokens(hyp))
    found = total = 0
    for t in terms:
        tt = " ".join(tokens(t))
        if not tt:
            continue
        n_ref = f" {ref_l} ".count(f" {tt} ")
        n_hyp = f" {hyp_l} ".count(f" {tt} ")
        total += n_ref
        found += min(n_ref, n_hyp)
    return found, total


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+")
    p.add_argument("--models", default=DEFAULT_MODELS)
    p.add_argument("--engine", default="auto", choices=["auto", "mlx", "faster"])
    p.add_argument("--no-vad", action="store_true")
    p.add_argument("--speakers", default="", help="comma-separated speaker names for the prompt")
    args = p.parse_args(argv)

    hw = detect()
    ev = load_event(PROJECT_ROOT / "config")
    speakers = [s.strip() for s in args.speakers.split(",") if s.strip()]
    glossary = ev.glossary.merged(speakers)
    prompt = build_initial_prompt(glossary.terms, speakers)
    out_dir = PROJECT_ROOT / "data" / "bench"
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"Hardware: {hw.summary()}")
    rows = []
    for model in [m.strip() for m in args.models.split(",") if m.strip()]:
        t0 = time.monotonic()
        try:
            engine = create_engine(args.engine, model, "auto", hw)
        except Exception as e:  # noqa: BLE001
            print(f"[{model}] cannot load: {e}")
            continue
        load_s = time.monotonic() - t0
        for f in args.files:
            src = Path(f).resolve()
            wav = out_dir / f"{src.stem}.16k.wav"
            if not wav.exists():
                audio.normalize(src, wav)
            tr = engine.transcribe_file(wav, initial_prompt=prompt, use_vad=not args.no_vad)
            apply_glossary(tr, glossary)
            ref_path = src.with_suffix(".truth.txt")
            row = {
                "ts": datetime.now(UTC).isoformat(timespec="seconds"), "host": platform.node(), "hw": hw.kind,
                "engine": engine.name, "model": model, "file": src.name, "audio_s": tr.duration,
                "load_s": round(load_s, 1), "asr_s": tr.asr.get("seconds"), "rtf": tr.asr.get("rtf"),
                "vad": not args.no_vad,
            }
            if ref_path.exists():
                ref = ref_path.read_text(encoding="utf-8")
                row["wer"] = round(wer(ref, tr.text), 4)
                found, total = term_accuracy(ref, tr.text, glossary.terms)
                row["terms_ok"] = f"{found}/{total}"
            (out_dir / f"{src.stem}.{model}.txt").write_text(tr.text, encoding="utf-8")
            rows.append(row)
            with (out_dir / "results.jsonl").open("a") as fh:
                fh.write(json.dumps(row) + "\n")
            print(f"[{model}] {src.name}: RTF={row['rtf']} WER={row.get('wer', '-')} terms={row.get('terms_ok', '-')}")
    if rows:
        print("\n| model | file | audio min | RTF | WER | PMI terms |\n|---|---|---|---|---|---|")
        for r in rows:
            print(f"| {r['model']} | {r['file']} | {r['audio_s'] / 60:.1f} | {r['rtf']} | {r.get('wer', '-')} "
                  f"| {r.get('terms_ok', '-')} |")
        print(f"\nSaved to {out_dir / 'results.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
