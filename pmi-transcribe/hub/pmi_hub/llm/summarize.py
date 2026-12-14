"""Summary, takeaways, quote candidates and audience paraphrases from a merged transcript.

Single pass for talks up to ~75 minutes, map-reduce over 15-minute blocks for longer ones.
Every response is validated against a JSON schema; invalid -> retry; still invalid -> LlmFailed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from ..pipeline.transcript import Segment, Transcript
from . import prompts
from .client import LlmClient, LlmError
from .schemas import BlockNotes, ReducedSummary, SessionSummary


class LlmFailed(RuntimeError):
    pass


@dataclass
class LlmResult:
    summary: list[str]
    takeaways: list[str]
    quotes: list[dict[str, Any]]  # [{"text", "segment_id"}] - unverified candidates
    audience: dict[int, str] = field(default_factory=dict)  # segment_id -> paraphrase
    model: str = ""
    mode: str = "single"

    def to_dict(self) -> dict[str, Any]:
        return {"summary": self.summary, "takeaways": self.takeaways, "quotes": self.quotes,
                "audience": {str(k): v for k, v in self.audience.items()}, "model": self.model,
                "mode": self.mode, "status": "AI draft - not reviewed"}


def _ask[T: BaseModel](client: LlmClient, user: str, model_cls: type[T], attempts: int) -> T:
    last_err = ""
    for _ in range(max(1, attempts)):
        prompt = user if not last_err else (
            user + "\n\nYour previous reply was rejected because it did not match the JSON schema. "
            "Reply again with valid JSON only."
        )
        try:
            raw = client.chat_json(prompts.SYSTEM, prompt, model_cls.model_json_schema())
        except LlmError as e:
            raise LlmFailed(str(e)) from e
        try:
            return model_cls.model_validate_json(raw)
        except ValidationError as e:
            last_err = f"{e.error_count()} validation errors"
    raise LlmFailed(f"LLM output did not match {model_cls.__name__} after {attempts} attempts ({last_err})")


def _blocks(tr: Transcript, minutes: int) -> list[list[tuple[int, Segment]]]:
    blocks: list[list[tuple[int, Segment]]] = [[]]
    limit = minutes * 60.0
    block_start = tr.segments[0].start if tr.segments else 0.0
    for sid, s in enumerate(tr.segments):
        if blocks[-1] and s.start - block_start >= limit:
            blocks.append([])
            block_start = s.start
        blocks[-1].append((sid, s))
    return [b for b in blocks if b]


def summarize(
    tr: Transcript,
    *,
    client: LlmClient,
    title: str,
    speakers: list[str],
    speaker_map: dict[str, str],
    attempts: int = 2,
    single_pass_max_minutes: int = 75,
    block_minutes: int = 15,
    max_prompt_chars: int = 90_000,
) -> LlmResult:
    all_segs = list(enumerate(tr.segments))
    audience_ids = {sid for sid, s in all_segs if prompts.is_audience(s, speaker_map)}
    body = prompts.render_segments(tr, all_segs, speaker_map)
    single = tr.duration <= single_pass_max_minutes * 60 and len(body) <= max_prompt_chars

    if single:
        out = _ask(client, prompts.session_prompt(title, speakers, body), SessionSummary, attempts)
        quotes = [q.model_dump() for q in out.quotes]
        audience = {a.segment_id: a.paraphrase for a in out.audience_questions if a.segment_id in audience_ids}
        return LlmResult(out.summary, out.takeaways, quotes, audience, client.model, "single")

    notes: list[str] = []
    quotes: list[dict[str, Any]] = []
    audience: dict[int, str] = {}
    blocks = _blocks(tr, block_minutes)
    for n, block in enumerate(blocks, 1):
        part = prompts.render_segments(tr, block, speaker_map)
        bo = _ask(client, prompts.block_prompt(title, speakers, part, n, len(blocks)), BlockNotes, attempts)
        notes.extend(bo.notes)
        quotes.extend(q.model_dump() for q in bo.quotes)
        ids = {sid for sid, _ in block}
        audience.update({a.segment_id: a.paraphrase for a in bo.audience_questions
                         if a.segment_id in audience_ids and a.segment_id in ids})
    red = _ask(client, prompts.reduce_prompt(title, speakers, notes), ReducedSummary, attempts)
    return LlmResult(red.summary, red.takeaways, quotes, audience, client.model, f"map-reduce:{len(blocks)}")
