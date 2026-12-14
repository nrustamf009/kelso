"""DEMO LLM (`LLM_BACKEND=fake`): a deterministic, extractive stand-in for Ollama.

Lets volunteers try the whole flow (and runs `make smoke`) without a model. Output is clearly marked DEMO.
It reads only the fenced transcript lines of the prompt and copies sentences, so quotes are exact.
"""

from __future__ import annotations

import re
from typing import Any

from ..pipeline.merge import AUDIENCE, MODERATOR

_LINE = re.compile(r"^\[(\d+)\] \((\d\d:\d\d:\d\d)\) ([^:]+): (.*)$")


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.split()) >= 6]


def extractive_demo(user: str, schema: dict[str, Any]) -> dict[str, Any]:
    lines = [m.groups() for m in (_LINE.match(x) for x in user.splitlines()) if m]
    speaker_lines = [(int(i), who, text) for i, _, who, text in lines if who not in (AUDIENCE, MODERATOR)]
    audience = [(int(i), text) for i, _, who, text in lines if who == AUDIENCE]
    sents = [s for _, _, t in speaker_lines for s in _sentences(t)]
    quotes = []
    for sid, _, text in sorted(speaker_lines, key=lambda x: -len(x[2]))[:3]:
        ss = _sentences(text)
        if ss:
            quotes.append({"text": ss[0], "segment_id": sid})
    aq = [{"segment_id": sid, "paraphrase": "DEMO paraphrase: an audience member asked a follow-up question."}
          for sid, _ in audience]
    props = schema.get("properties", {})
    if "notes" in props:
        return {"notes": (sents[:4] or ["(DEMO) No speaker content in this part."]),
                "quotes": quotes[:2], "audience_questions": aq}
    summary = ["(DEMO summary, not AI) " + " ".join(sents[:3])] if sents else ["(DEMO) No content."]
    takeaways = (sents[:5] + ["(DEMO) takeaway"] * 5)[:5]
    if "quotes" not in props:  # reduce step
        return {"summary": summary, "takeaways": takeaways}
    return {"summary": summary, "takeaways": takeaways, "quotes": quotes, "audience_questions": aq}
