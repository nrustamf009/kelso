"""Personal-data masking before text leaves a tier boundary.

Regex baseline that always runs. If `any-guardrail` is installed and
CLEARWAY_GUARDRAIL is set, it can be added on top (phase 2). Regex alone does
not catch personal names; that is why tier 2 text never goes to cloud models
in the first place (see tiers.py). Masking is a second line of defence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"),
    "phone": re.compile(r"(?<!\w)\+?\d[\d\s().-]{7,}\d(?!\w)"),
    # aircraft registrations: C-FABC, G-ABCD, D-AIBC, N123AB, N12345
    "aircraft_reg": re.compile(r"\b(?:[A-Z]{1,2}-[A-Z]{3,4}|N\d{1,5}[A-Z]{0,2})\b"),
    # staff or badge numbers written as "badge 12345", "ID#A1234", "employee no. 5531"
    "staff_id": re.compile(r"\b(?:badge|id|employee|staff)\s*(?:no\.?|number|#)?\s*[:#]?\s*[A-Z]?\d{3,8}\b", re.I),
}


@dataclass
class MaskResult:
    text: str
    findings: dict[str, int] = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.findings)


def mask_pii(text: str) -> MaskResult:
    findings: dict[str, int] = {}
    out = text
    for kind, pat in PATTERNS.items():
        out, n = pat.subn(f"[{kind.upper()}]", out)
        if n:
            findings[kind] = n
    return MaskResult(out, findings)
