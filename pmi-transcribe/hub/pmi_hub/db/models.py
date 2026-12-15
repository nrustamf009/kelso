"""Database tables. All datetimes are timezone-aware UTC (see `utcnow`)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC)


def aware(dt: datetime) -> datetime:
    """SQLite may hand back naive datetimes; ours are always UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class Status(StrEnum):
    RECORDING = "RECORDING"
    UPLOADED = "UPLOADED"
    NORMALIZED = "NORMALIZED"
    TRANSCRIBED = "TRANSCRIBED"
    DIARIZED = "DIARIZED"
    MERGED = "MERGED"
    SUMMARIZED = "SUMMARIZED"
    VERIFIED = "VERIFIED"
    DRAFT_IN_DOCS = "DRAFT_IN_DOCS"
    APPROVED = "APPROVED"
    ARCHIVED_ONLY = "ARCHIVED_ONLY"  # no recording consent: audio kept on hub, nothing else
    FAILED = "FAILED"  # see TalkSession.failed_step -> shown as FAILED_<STEP>


# Pipeline steps in order, the status reached after each, and the worker lane that runs it.
STEPS: list[tuple[str, Status, str]] = [
    ("normalize", Status.NORMALIZED, "io"),
    ("transcribe", Status.TRANSCRIBED, "asr"),
    ("diarize", Status.DIARIZED, "asr"),
    ("merge", Status.MERGED, "io"),
    ("summarize", Status.SUMMARIZED, "llm"),
    ("verify", Status.VERIFIED, "io"),
    ("publish_draft", Status.DRAFT_IN_DOCS, "io"),
]
STEP_NAMES = [s[0] for s in STEPS]
STEP_LANE = {s[0]: s[2] for s in STEPS} | {"assemble": "io", "publish_approved": "io"}


class Device(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    name: str = ""
    token_hash: str = Field(index=True, unique=True)
    created_at: datetime = Field(default_factory=utcnow)
    revoked_at: datetime | None = None
    last_seen_at: datetime | None = None
    last_level_db: float | None = None
    last_recording_id: str | None = None
    last_seq: int | None = None
    battery: float | None = None
    queue_len: int | None = None
    is_recording: bool = False


class PairingCode(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    code_hash: str = Field(index=True, unique=True)
    room_id: str
    created_by: str = ""
    expires_at: datetime
    used_at: datetime | None = None


class TalkSession(SQLModel, table=True):
    __tablename__ = "talk_session"

    id: int | None = Field(default=None, primary_key=True)
    room_id: str = Field(index=True)
    schedule_key: str = ""
    title: str = ""
    speakers_json: str = "[]"  # [{"name":..., "company":...}]
    scheduled_start: datetime | None = None
    scheduled_end: datetime | None = None
    consent_recording: bool = False
    consent_ai_processing: bool = False
    consent_publish_quotes: bool = False
    consent_publish_full: bool = False
    diarization: str = "auto"
    status: str = Field(default=Status.RECORDING, index=True)
    failed_step: str | None = None
    error: str | None = None
    source: str = "upload"  # upload | inbox | cli
    source_ref: str = ""
    audio_path: str | None = None  # 16 kHz mono WAV for ASR
    archive_path: str | None = None  # Opus archive
    duration_s: float | None = None
    speaker_map_json: str = "{}"  # {"SPEAKER_00": "Avery Lindqvist", ...}
    private_doc_id: str | None = None
    private_url: str | None = None
    review_doc_id: str | None = None
    review_url: str | None = None
    approved_doc_id: str | None = None
    approved_url: str | None = None
    approved_by: str | None = None
    approved_at: datetime | None = None
    audio_deleted_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    @property
    def speakers(self) -> list[dict[str, str]]:
        return json.loads(self.speakers_json or "[]")

    @property
    def speaker_map(self) -> dict[str, str]:
        return json.loads(self.speaker_map_json or "{}")

    @property
    def display_status(self) -> str:
        if self.status == Status.FAILED and self.failed_step:
            return f"FAILED_{self.failed_step.upper()}"
        return self.status

    @property
    def can_publish(self) -> bool:
        return self.consent_publish_quotes or self.consent_publish_full


class Recording(SQLModel, table=True):
    id: str = Field(primary_key=True)  # client-generated UUID (idempotent create)
    device_id: int | None = Field(default=None, index=True)
    room_id: str = Field(index=True)
    session_id: int | None = Field(default=None, index=True)
    mime: str = "audio/mp4"
    kind: str = "segments"  # segments: each chunk is a standalone file; stream: byte-concatenate
    group_id: str | None = Field(default=None, index=True)  # parts of one talk (recording resumed after a stop)
    started_at: datetime | None = None
    expected_chunks: int | None = None
    finalized_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Chunk(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("recording_id", "seq"),)

    id: int | None = Field(default=None, primary_key=True)
    recording_id: str = Field(index=True)
    seq: int
    sha256: str
    size: int
    path: str
    received_at: datetime = Field(default_factory=utcnow)


class Quote(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(index=True)
    text: str
    speaker: str = ""
    start: float | None = None
    end: float | None = None
    word_start: int | None = None
    word_end: int | None = None
    # Set by code (verify/quotes.py): verified = exact match; needs_review = near match; rejected
    check: str = "verified"
    score: float = 100.0
    # Set by a human editor
    review: str = "pending"  # pending | approved | rejected
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    source: str = "llm"


class Job(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    session_id: int | None = Field(default=None, index=True)
    recording_id: str | None = None
    step: str
    lane: str = Field(index=True)
    status: str = Field(default="queued", index=True)  # queued | running | done | failed
    attempts: int = 0
    max_attempts: int = 3
    not_before: datetime = Field(default_factory=utcnow)
    error: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    finished_at: datetime | None = None


class AuditLog(SQLModel, table=True):
    """Append-only. UPDATE and DELETE are blocked by SQLite triggers (see db/engine.py)."""

    __tablename__ = "audit_log"

    id: int | None = Field(default=None, primary_key=True)
    ts: datetime = Field(default_factory=utcnow)
    actor: str
    action: str
    session_id: int | None = None
    object_type: str = ""
    object_id: str = ""
    details_json: str = "{}"
    prev_hash: str = ""
    hash: str = ""

    @property
    def details(self) -> dict[str, Any]:
        return json.loads(self.details_json or "{}")


class InboxFile(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    storage_file_id: str = Field(index=True)
    room_id: str
    name: str
    md5: str = Field(default="", index=True)
    sha256: str = Field(default="", index=True)
    size: int = 0
    session_id: int | None = None
    status: str = "processed"  # processed | duplicate | error
    error: str | None = None
    seen_at: datetime = Field(default_factory=utcnow)


class Person(SQLModel, table=True):
    """Editors and admins added from the admin page (in addition to HUB_ADMIN_EMAILS / HUB_EDITOR_EMAILS)."""

    email: str = Field(primary_key=True)  # lower-case
    role: str = "editor"  # editor | admin
    added_by: str = ""
    added_at: datetime = Field(default_factory=utcnow)
