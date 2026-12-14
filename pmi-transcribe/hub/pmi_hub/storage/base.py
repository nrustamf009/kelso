"""`StorageBackend`: where documents, exports, the Index sheet and the Drive Inbox live.

Folder layout (same for every backend):
  <root>/<event folder>/<Room>/{Private,Review,Approved}
  <root>/Inbox/<Room>            <- volunteers drop recordings here
  <root>/Inbox/_processed        <- picked-up files are moved here (deleted after the retention period)
  <root>/<event folder>/Index    <- one row per session
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

INDEX_COLUMNS = [
    "session_id", "room", "start", "title", "speakers", "status",
    "private_url", "review_url", "approved_url", "updated_utc",
]
PRIVATE, REVIEW, APPROVED = "Private", "Review", "Approved"
INBOX, PROCESSED = "Inbox", "_processed"


@dataclass
class FileRef:
    id: str
    url: str
    name: str = ""


@dataclass
class InboxItem:
    id: str
    name: str
    size: int
    md5: str
    created: datetime | None
    room_name: str


class StorageBackend(ABC):
    name = "base"

    @abstractmethod
    def put_doc(self, folder: tuple[str, ...], title: str, html: str, existing_id: str | None = None) -> FileRef:
        """Create (or replace the content of) a document from HTML. Google: converted to a Google Doc."""

    @abstractmethod
    def put_file(self, folder: tuple[str, ...], name: str, data: bytes, mime: str) -> FileRef:
        """Create or replace a plain file by name in the folder."""

    @abstractmethod
    def move(self, file_id: str, folder: tuple[str, ...]) -> FileRef: ...

    @abstractmethod
    def delete(self, file_id: str) -> None: ...

    @abstractmethod
    def list_inbox(self, room_name: str) -> list[InboxItem]: ...

    @abstractmethod
    def download(self, file_id: str, dest: Path) -> Path: ...

    @abstractmethod
    def mark_processed(self, file_id: str) -> None: ...

    @abstractmethod
    def upsert_index(self, event_folder: str, row: dict[str, Any]) -> None: ...

    @abstractmethod
    def purge_processed(self, before: datetime) -> int:
        """Delete files in Inbox/_processed older than `before` (retention). Returns count."""

    def ensure_inbox_folders(self, room_names: list[str]) -> None:
        """Create Inbox/<Room> folders so volunteers see where to drop files."""
        for name in room_names:
            self.list_inbox(name)
