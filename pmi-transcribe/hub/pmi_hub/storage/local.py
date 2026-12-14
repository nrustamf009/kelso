"""Local folder backend. Works offline, in tests, or with "Google Drive for desktop" syncing the folder."""

from __future__ import annotations

import csv
import hashlib
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .base import INBOX, INDEX_COLUMNS, PROCESSED, FileRef, InboxItem, StorageBackend

_SAFE = re.compile(r"[^\w\-. \[\]()]+")


def safe_name(name: str) -> str:
    return _SAFE.sub("_", name).strip()[:180] or "untitled"


class LocalStorage(StorageBackend):
    name = "local"

    def __init__(self, root: Path, base_url: str = ""):
        self.root = root
        self.base_url = base_url.rstrip("/")
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, folder: tuple[str, ...]) -> Path:
        d = self.root.joinpath(*[safe_name(p) for p in folder])
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _ref(self, path: Path) -> FileRef:
        rel = path.relative_to(self.root).as_posix()
        url = f"{self.base_url}/drive/{rel}" if self.base_url else path.resolve().as_uri()
        return FileRef(id=rel, url=url, name=path.name)

    def _path(self, file_id: str) -> Path:
        p = (self.root / file_id).resolve()
        if not p.is_relative_to(self.root.resolve()):
            raise ValueError("path escapes storage root")
        return p

    def put_doc(self, folder, title, html, existing_id=None):
        if existing_id and self._path(existing_id).exists():
            self._path(existing_id).unlink()
        path = self._dir(folder) / f"{safe_name(title)}.html"
        path.write_text(html, encoding="utf-8")
        return self._ref(path)

    def put_file(self, folder, name, data, mime):
        path = self._dir(folder) / safe_name(name)
        path.write_bytes(data)
        return self._ref(path)

    def move(self, file_id, folder):
        src = self._path(file_id)
        dst = self._dir(folder) / src.name
        shutil.move(src, dst)
        return self._ref(dst)

    def delete(self, file_id):
        self._path(file_id).unlink(missing_ok=True)

    def list_inbox(self, room_name):
        d = self._dir((INBOX, room_name))
        items = []
        for p in sorted(d.iterdir()):
            if not p.is_file() or p.name.startswith("."):
                continue
            items.append(InboxItem(
                id=self._ref(p).id, name=p.name, size=p.stat().st_size,
                md5=hashlib.md5(p.read_bytes(), usedforsecurity=False).hexdigest(),
                created=datetime.fromtimestamp(p.stat().st_mtime, UTC), room_name=room_name,
            ))
        return items

    def download(self, file_id, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self._path(file_id), dest)
        return dest

    def mark_processed(self, file_id):
        src = self._path(file_id)
        dst = self._dir((INBOX, PROCESSED)) / f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{src.name}"
        shutil.move(src, dst)

    def purge_processed(self, before):
        n = 0
        for p in self._dir((INBOX, PROCESSED)).glob("*"):
            if datetime.fromtimestamp(p.stat().st_mtime, UTC) < before:
                p.unlink(missing_ok=True)
                n += 1
        return n

    def upsert_index(self, event_folder, row: dict[str, Any]):
        path = self._dir((event_folder,)) / "Index.csv"
        rows: list[dict[str, str]] = []
        if path.exists():
            with path.open(newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        row = {k: str(row.get(k, "") or "") for k in INDEX_COLUMNS}
        for i, r in enumerate(rows):
            if r.get("session_id") == row["session_id"]:
                rows[i] = row
                break
        else:
            rows.append(row)
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=INDEX_COLUMNS)
            w.writeheader()
            w.writerows(rows)
