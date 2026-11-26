"""Generate reproducible synthetic incidents for demos and tests.

python scripts/generate_incidents.py --n 200 --seed 7 > data/synthetic/incidents.jsonl
Stands 50-55 get more events on purpose, so the "hotspot" demo question has an answer.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

NARRATIVES = {
    "ground_collision": "The {eq} touched the aircraft door sill while positioning at stand {stand}. Minor scratch seen.",
    "near_miss_vehicle": "A {eq} passed close behind the aircraft while the beacon was still on at stand {stand}.",
    "jet_blast": "Loose cones were blown across stand {stand} during engine start of the neighbouring aircraft.",
    "fod": "Found a metal clip near the nose wheel at stand {stand} during the FOD walk.",
    "injury": "Colleague twisted an ankle stepping off the {eq} at stand {stand}. First aid given.",
    "dangerous_goods": "A box with a dangerous goods label was wet at one corner during loading at stand {stand}.",
    "loading_error": "Two bags loaded in the wrong hold compared with the load instruction at stand {stand}.",
    "speeding": "A {eq} drove faster than walking pace within 15 metres of the aircraft at stand {stand}.",
    "ppe": "Team member without hearing protection near a running APU at stand {stand}.",
    "fuel_spill": "Small fuel spill under the wing during fuelling at stand {stand}. Spill kit used.",
    "weather_procedure": "Loading continued for a few minutes after the red lightning alert at stand {stand}.",
}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rnd = random.Random(a.seed)
    tax = yaml.safe_load((ROOT / "data" / "taxonomy.yaml").read_text(encoding="utf-8"))
    cats = list(tax["categories"])
    hot = ["50", "51", "52", "53", "54", "55"]
    start = datetime(2026, 8, 1, tzinfo=UTC)
    for i in range(a.n):
        cat = rnd.choice(cats)
        stand = rnd.choice(hot) if rnd.random() < 0.55 else rnd.choice(tax["stands"])
        eq = rnd.choice(tax["equipment"][:-1])
        occurred = start + timedelta(minutes=rnd.randint(0, 110 * 24 * 60))
        reported = occurred + timedelta(minutes=rnd.randint(5, 600))
        info = tax["categories"][cat]
        print(json.dumps({
            "id": f"DEMO-{i + 1:04d}",
            "demo": "DEMO - synthetic content",
            "category": cat,
            "mandatory": info["mandatory"],
            "severity": rnd.choice(info["severity"]),
            "phase": rnd.choice(tax["phases"]),
            "stand": stand,
            "equipment": eq,
            "occurred_at": occurred.isoformat(timespec="minutes"),
            "reported_at": reported.isoformat(timespec="minutes"),
            "narrative": NARRATIVES[cat].format(eq=eq.replace("_", " "), stand=stand),
            "reporter_ref": f"R{rnd.randint(1, 60):03d}",
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
