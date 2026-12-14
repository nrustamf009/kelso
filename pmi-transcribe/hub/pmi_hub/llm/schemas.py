"""JSON schemas the local LLM must follow. Anything else is rejected and retried."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuoteCandidate(_Strict):
    text: str = Field(min_length=8, max_length=500, description="Verbatim words copied from one segment")
    segment_id: int = Field(ge=0, description="Id of the segment the quote was copied from")


class AudienceParaphrase(_Strict):
    segment_id: int = Field(ge=0)
    paraphrase: str = Field(min_length=3, max_length=400, description="Neutral paraphrase, no names")


class SessionSummary(_Strict):
    summary: list[str] = Field(min_length=1, max_length=6, description="3-5 short paragraphs")
    takeaways: list[str] = Field(min_length=3, max_length=7, description="5 key takeaways")
    quotes: list[QuoteCandidate] = Field(default_factory=list, max_length=10)
    audience_questions: list[AudienceParaphrase] = Field(default_factory=list)


class BlockNotes(_Strict):
    """Map step for long recordings (one 15-minute block)."""

    notes: list[str] = Field(min_length=1, max_length=12)
    quotes: list[QuoteCandidate] = Field(default_factory=list, max_length=5)
    audience_questions: list[AudienceParaphrase] = Field(default_factory=list)


class ReducedSummary(_Strict):
    summary: list[str] = Field(min_length=1, max_length=6)
    takeaways: list[str] = Field(min_length=3, max_length=7)
