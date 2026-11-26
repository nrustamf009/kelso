"""Evaluate mcp-sop retrieval and answers on eval/sop_questions.yaml.

Usage: python eval/run_eval.py [--min-accuracy 0.95] [--show-failures]
Exit code 1 if accuracy is below the minimum or any "not covered" question gets an answer.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "services" / "mcp-sop"), str(ROOT / "services" / "gateway")]

import answer as ans  # noqa: E402
from ingest import load_dir  # noqa: E402
from retrieval import Index, load_embedder  # noqa: E402


def key(h) -> str:
    return f"{h.clause.doc_id} §{h.clause.number}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-accuracy", type=float, default=None,
                    help="default: 0.95 in hybrid mode (the target), 0.90 in BM25-only mode (regression floor)")
    ap.add_argument("--show-failures", action="store_true")
    a = ap.parse_args()

    _, clauses = load_dir(ROOT / "data" / "synthetic" / "sop")
    index = Index(clauses, embedder=load_embedder())
    cases = yaml.safe_load((ROOT / "eval" / "sop_questions.yaml").read_text(encoding="utf-8"))

    covered_ok = covered_n = refused_ok = refused_n = skipped = 0
    false_answers, failures, lat = [], [], []
    for c in cases:
        if c.get("requires") == "embeddings" and index.embedder is None:
            skipped += 1
            continue
        t0 = time.perf_counter()
        hits = index.search(c["q"], 4)
        if hits:
            ans.extractive(c["q"], hits)
        lat.append((time.perf_counter() - t0) * 1000)
        exp = c["expect"]
        if exp is None:
            refused_n += 1
            if hits:
                false_answers.append((c["q"], key(hits[0]), round(hits[0].coverage, 3)))
            else:
                refused_ok += 1
            continue
        covered_n += 1
        accept = exp if isinstance(exp, list) else [exp]
        if hits and key(hits[0]) in accept:
            covered_ok += 1
        else:
            failures.append((c["q"], accept, key(hits[0]) if hits else "no_basis",
                             round(hits[0].coverage, 3) if hits else None))

    acc = covered_ok / covered_n if covered_n else 0.0
    floor = a.min_accuracy if a.min_accuracy is not None else (0.95 if index.embedder else 0.90)
    print(f"retrieval mode      : {index.mode}")
    print(f"covered accuracy    : {covered_ok}/{covered_n} = {acc:.1%}")
    print(f"not covered refused : {refused_ok}/{refused_n}  (false answers: {len(false_answers)})")
    print(f"skipped (need embeddings): {skipped}")
    if lat:
        print(f"latency ms          : p50 {statistics.median(lat):.1f} | p95 {sorted(lat)[int(len(lat) * .95) - 1]:.1f}")
    if a.show_failures or failures or false_answers:
        for q, accept, got, s in failures:
            print(f"  MISS  {q!r}: expected {accept}, got {got} ({s})")
        for q, got, s in false_answers:
            print(f"  FALSE {q!r}: answered with {got} ({s})")
    if index.embedder is None and a.min_accuracy is None:
        print("note                : BM25-only run; 0.90 is a regression floor. The 95% target needs embeddings.")
    ok = acc >= floor and not false_answers
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
