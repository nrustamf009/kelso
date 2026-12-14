"""HTML for the Google Docs (Drive converts it). Every piece of transcript/LLM text is HTML-escaped.

kinds:
  private  - everything incl. verbatim audience remarks; only for the Private folder
  review   - [DRAFT], respects publish consents, audience remarks paraphrased without names
  approved - same as review, but only human-approved, code-verified quotes; "reviewed by <editor>"
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from .pipeline.diarize import PYANNOTE_ATTRIBUTION
from .pipeline.export import label
from .pipeline.merge import AUDIENCE
from .pipeline.transcript import Transcript, fmt_ts

AUDIENCE_MARK = "[Audience question — paraphrased]"
AUDIENCE_PENDING = "[Audience question — paraphrase pending editor review]"
AI_FOOTER = ("AI-generated content reviewed by a human. Summaries and highlights were drafted by a local AI "
             "model and checked by a chapter volunteer; quotes are checked word-for-word against the transcript.")


@dataclass
class DocQuote:
    text: str
    speaker: str
    start: float | None
    check: str
    review: str


@dataclass
class DocContent:
    kind: str  # private | review | approved
    room_name: str
    title: str
    speakers: list[str]
    start: datetime | None  # aware
    duration_s: float | None
    asr_model: str
    consent: dict[str, bool]
    transcript: Transcript | None
    speaker_map: dict[str, str]
    summary: list[str] = field(default_factory=list)
    takeaways: list[str] = field(default_factory=list)
    quotes: list[DocQuote] = field(default_factory=list)
    audience: dict[int, str] = field(default_factory=dict)  # segment index -> paraphrase
    reviewed_by: str = ""
    diarized_with_pyannote: bool = False
    event_name: str = ""
    tz: str = "America/Vancouver"


def doc_title(c: DocContent) -> str:
    when = c.start.astimezone(ZoneInfo(c.tz)).strftime("%Y-%m-%d %H:%M") if c.start else "undated"
    who = ", ".join(c.speakers) or "Unknown speaker"
    prefix = {"private": "[PRIVATE] ", "review": "[DRAFT] ", "approved": ""}[c.kind]
    return f"{prefix}{c.room_name} — {when} — {c.title or 'Untitled session'} — {who}"


def _p(text: str) -> str:
    return f"<p>{escape(text)}</p>"


def render(c: DocContent) -> str:
    public = c.kind != "private"
    out = [
        "<html><head><meta charset='utf-8'></head><body>",
        f"<h1>{escape(doc_title(c))}</h1>",
    ]
    consent = ", ".join(f"{k.replace('_', ' ')}: {'yes' if v else 'no'}" for k, v in c.consent.items())
    meta = [
        ("Event", c.event_name), ("Room", c.room_name),
        ("Time", c.start.astimezone(ZoneInfo(c.tz)).strftime("%Y-%m-%d %H:%M %Z") if c.start else "—"),
        ("Speaker(s)", ", ".join(c.speakers) or "—"),
        ("Duration", fmt_ts(c.duration_s or 0)), ("ASR model", c.asr_model or "—"), ("Consent", consent),
        ("Status", {"private": "Private — not for publication", "review": "DRAFT — awaiting human review",
                    "approved": f"Approved by {c.reviewed_by}"}[c.kind]),
    ]
    out.append("<table border='1' cellpadding='4'>")
    for k, v in meta:
        out.append(f"<tr><td><b>{escape(k)}</b></td><td>{escape(v)}</td></tr>")
    out.append("</table>")

    if c.summary:
        reviewed = c.reviewed_by if c.kind == "approved" else "—"
        out.append("<h2>Summary</h2>")
        out.append(f"<p><i>AI draft, reviewed by: {escape(reviewed)}</i></p>")
        out.extend(_p(par) for par in c.summary)
    if c.takeaways:
        out.append("<h2>Key takeaways</h2><ul>")
        out.extend(f"<li>{escape(t)}</li>" for t in c.takeaways)
        out.append("</ul>")

    show_quotes = (not public) or c.consent.get("publish_quotes", False)
    quotes = c.quotes
    if c.kind == "approved":
        quotes = [q for q in quotes if q.review == "approved" and q.check == "verified"]
    elif c.kind == "review":
        quotes = [q for q in quotes if q.review != "rejected" and q.check in ("verified", "needs_review")]
    if show_quotes and quotes:
        out.append("<h2>Quotes</h2>")
        for q in quotes:
            status = {"verified": "verified word-for-word", "needs_review": "NEEDS REVIEW: near match"}.get(
                q.check, q.check)
            if c.kind != "approved":
                status += f"; editor: {q.review}"
            ts = fmt_ts(q.start) if q.start is not None else "—"
            out.append(f"<blockquote>“{escape(q.text)}”<br>— {escape(q.speaker)} [{ts}]"
                       + ("" if c.kind == "approved" else f" <i>({escape(status)})</i>") + "</blockquote>")

    show_transcript = c.transcript is not None and ((not public) or c.consent.get("publish_full", False))
    if show_transcript and c.transcript is not None:
        out.append("<h2>Transcript</h2>")
        for i, s in enumerate(c.transcript.segments):
            who = label(s.speaker, c.speaker_map)
            ts = fmt_ts(s.start)
            if public and who == AUDIENCE:
                para = c.audience.get(i)
                text = f"{AUDIENCE_MARK} {para}" if para else AUDIENCE_PENDING
                out.append(f"<p><b>Audience</b> [{ts}] <i>{escape(text)}</i></p>")
            else:
                out.append(f"<p><b>{escape(who)}</b> [{ts}] {escape(s.text)}</p>")
    elif public and c.transcript is not None:
        out.append("<p><i>Full transcript not published (no consent). Kept in the Private folder.</i></p>")

    out.append("<hr>")
    out.append(f"<p><small>{escape(AI_FOOTER)}</small></p>")
    if c.diarized_with_pyannote:
        out.append(f"<p><small>{escape(PYANNOTE_ATTRIBUTION)}</small></p>")
    out.append("</body></html>")
    return "\n".join(out)


def consent_dict(s: Any) -> dict[str, bool]:
    return {
        "recording": bool(s.consent_recording), "ai_processing": bool(s.consent_ai_processing),
        "publish_quotes": bool(s.consent_publish_quotes), "publish_full": bool(s.consent_publish_full),
    }
