"""Plain-language presentation of sessions for the web pages (status words, colours, review checklist)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..db.models import STEP_NAMES, Status, TalkSession

PROCESSING = {Status.UPLOADED, Status.NORMALIZED, Status.TRANSCRIBED, Status.DIARIZED, Status.MERGED,
              Status.SUMMARIZED, Status.VERIFIED}
STEP_WORDS = {
    "normalize": "Preparing audio", "transcribe": "Transcribing", "diarize": "Separating speakers",
    "merge": "Building the transcript", "summarize": "Writing the summary", "verify": "Checking quotes",
    "publish_draft": "Making documents",
}
STATUS_AFTER = {Status.UPLOADED: 0, Status.NORMALIZED: 1, Status.TRANSCRIBED: 2, Status.DIARIZED: 3,
                Status.MERGED: 4, Status.SUMMARIZED: 5, Status.VERIFIED: 6}


@dataclass(frozen=True)
class StatusView:
    key: str     # filter key: recording | processing | review | private | published | failed | audio_only
    label: str   # short badge text
    tone: str    # css tone: rec | info | warn | ok | bad | muted
    hint: str    # one sentence: what happens next / what to do


def status_view(s: TalkSession) -> StatusView:
    st = s.status
    if st == Status.RECORDING:
        return StatusView("recording", "Recording", "rec", "The room phone is recording or still uploading.")
    if st in PROCESSING:
        i = STATUS_AFTER[st]
        step = STEP_WORDS[STEP_NAMES[min(i, len(STEP_NAMES) - 1)]]
        return StatusView("processing", "Processing", "info",
                          f"Step {i + 1} of {len(STEP_NAMES)}: {step.lower()}. No action needed.")
    if st == Status.DRAFT_IN_DOCS:
        if s.can_publish:
            return StatusView("review", "Ready for review", "warn", "Check names, summary and quotes, then Approve.")
        return StatusView("private", "Private only", "muted",
                          "No publishing consent: the documents stay in Private. Nothing to approve.")
    if st == Status.APPROVED:
        return StatusView("published", "Published", "ok", "The approved document is in the Approved folder.")
    if st == Status.ARCHIVED_ONLY:
        return StatusView("audio_only", "Audio only", "muted",
                          "No recording consent: the audio is kept on the hub, nothing was transcribed.")
    step = STEP_WORDS.get(s.failed_step or "", s.failed_step or "a step")
    return StatusView("failed", "Needs attention", "bad", f"{step} failed. Open it and press Retry.")


FILTERS = [("", "All"), ("review", "To review"), ("failed", "Needs attention"), ("processing", "Processing"),
           ("published", "Published"), ("private", "Private only"), ("audio_only", "Audio only"),
           ("unscheduled", "Without a talk")]


def matches(s: TalkSession, key: str) -> bool:
    if not key:
        return True
    if key == "unscheduled":
        return not s.schedule_key and s.status != Status.RECORDING
    return status_view(s).key == key


@dataclass
class ReviewItem:
    anchor: str
    title: str
    done: bool
    detail: str


def review_checklist(view: dict[str, Any], actions: set[str]) -> list[ReviewItem]:
    """What an editor should do before Approve. Soft guidance: Approve is not blocked by it."""
    items = []
    n_voices = len(view["speaker_labels"])
    items.append(ReviewItem("speakers", "Check who is speaking", "speakers.mapped" in actions,
                            f"{n_voices} voice{'s' if n_voices != 1 else ''} found" if n_voices else "One voice"))
    if view["summary"] or view["takeaways"]:
        items.append(ReviewItem("summary", "Read the summary", view["summary_saved"],
                                "Edited" if view["summary_saved"] else "AI draft, not checked yet"))
    pending = sum(1 for q in view["quotes"] if q.review == "pending")
    approved = sum(1 for q in view["quotes"] if q.review == "approved")
    if view["quotes"]:
        items.append(ReviewItem("quotes", "Approve or reject quotes", pending == 0,
                                f"{pending} to decide, {approved} approved" if pending else f"{approved} approved"))
    aud = [x for x in view["segments"] if x["who"] == "Audience"]
    if aud:
        missing = sum(1 for x in aud if not x["paraphrase_saved"])
        items.append(ReviewItem("audience", "Rewrite audience questions without names", missing == 0,
                                f"{missing} of {len(aud)} still to write" if missing else f"All {len(aud)} done"))
    return items


# Short confirmations shown after a form is saved (`?done=<key>` on the redirect).
FLASH = {
    "speakers": "Speakers saved", "text": "Summary saved", "paraphrases": "Audience questions saved",
    "term": "Word fixed in this talk", "term_glossary": "Word fixed and added to the glossary",
    "quote": "Quote added", "approved": "Published to Approved", "unpublished": "Removed from Approved",
    "retry": "Trying again: this takes a few minutes", "consent": "Consent saved",
    "assigned": "Assigned: processing again",
    "talk": "Talk saved", "talk_deleted": "Talk deleted", "room": "Room saved", "person": "Person saved",
    "person_removed": "Person removed", "revoked": "Phone removed: it can no longer upload",
    "reload": "Config files reloaded", "paired": "Phone paired",
}


def flash_for(done: str | None) -> dict[str, str] | None:
    if done and done in FLASH:
        return {"text": FLASH[done], "tone": ""}
    return None
