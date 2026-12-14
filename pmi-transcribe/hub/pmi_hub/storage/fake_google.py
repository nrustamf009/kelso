"""In-memory stand-in for the Drive v3 and Sheets v4 clients (the subset the hub uses).

Used by tests and by `STORAGE_BACKEND=dry_run`: the real `GoogleDriveStorage` code runs unchanged,
every call is written to a JSON-lines log, and the "drive" is persisted to a JSON file so a dry run
can be inspected (`data/dry_run_drive.json`). No network access, no credentials.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any

_lock = threading.RLock()


class _Req:
    def __init__(self, fn, fake_bytes: bytes | None = None):
        self._fn = fn
        if fake_bytes is not None:
            self.fake_bytes = fake_bytes

    def execute(self, num_retries: int = 0):
        return self._fn()


def _media_bytes(media: Any) -> bytes:
    if media is None:
        return b""
    return media.getbytes(0, media.size())


class FakeDrive:
    def __init__(self, state_path: Path | None = None, log_path: Path | None = None,
                 shared_drive_id: str = "fake-drive"):
        self.state_path = state_path
        self.log_path = log_path
        self.shared_drive_id = shared_drive_id
        self.files_by_id: dict[str, dict[str, Any]] = {}
        self.blobs: dict[str, bytes] = {}
        self.sheets_data: dict[str, list[list[str]]] = {}
        if state_path and state_path.exists():
            st = json.loads(state_path.read_text())
            self.files_by_id = st["files"]
            self.sheets_data = st.get("sheets", {})
            self.blobs = {k: bytes.fromhex(v) for k, v in st.get("blobs", {}).items()}

    # --- persistence/log ---
    def _save(self) -> None:
        if self.state_path:
            self.state_path.write_text(json.dumps({
                "files": self.files_by_id, "sheets": self.sheets_data,
                "blobs": {k: v.hex() for k, v in self.blobs.items() if len(v) < 2_000_000},
            }, indent=1))

    def _log(self, op: str, **kw: Any) -> None:
        if self.log_path:
            with self.log_path.open("a") as f:
                f.write(json.dumps({"op": op, **kw}, default=str) + "\n")

    # --- test helpers ---
    def add_file(self, parent: str, name: str, data: bytes, mime: str = "audio/mp4") -> str:
        with _lock:
            fid = uuid.uuid4().hex[:16]
            self.files_by_id[fid] = {
                "id": fid, "name": name, "mimeType": mime, "parents": [parent], "trashed": False,
                "size": str(len(data)), "md5Checksum": hashlib.md5(data, usedforsecurity=False).hexdigest(),
                "createdTime": "2027-03-12T17:05:00Z", "webViewLink": f"https://docs.example/fake/{fid}",
            }
            self.blobs[fid] = data
            self._save()
            return fid

    def find_path(self, *names: str) -> dict[str, Any] | None:
        parent = self.shared_drive_id
        found = None
        for n in names:
            found = next((f for f in self.files_by_id.values()
                          if f["name"] == n and parent in f["parents"] and not f["trashed"]), None)
            if not found:
                return None
            parent = found["id"]
        return found

    def children(self, parent_id: str) -> list[dict[str, Any]]:
        return [f for f in self.files_by_id.values() if parent_id in f["parents"] and not f["trashed"]]

    # --- Drive API surface ---
    def files(self) -> FakeDrive:
        return self

    def _match(self, f: dict[str, Any], q: str) -> bool:
        for m in re.finditer(r"name = '((?:[^'\\]|\\.)*)'", q):
            if f["name"] != m.group(1).replace("\\'", "'").replace("\\\\", "\\"):
                return False
        for m in re.finditer(r"'([^']+)' in parents", q):
            if m.group(1) not in f["parents"]:
                return False
        for m in re.finditer(r"mimeType = '([^']+)'", q):
            if f["mimeType"] != m.group(1):
                return False
        for m in re.finditer(r"mimeType != '([^']+)'", q):
            if f["mimeType"] == m.group(1):
                return False
        for m in re.finditer(r"not mimeType contains '([^']+)'", q):
            if m.group(1) in f["mimeType"]:
                return False
        return not ("trashed = false" in q and f["trashed"])

    def list(self, q: str = "", fields: str = "", pageSize: int = 100, pageToken: str | None = None, **_: Any):  # noqa: N803
        def run():
            with _lock:
                return {"files": [dict(f) for f in self.files_by_id.values() if self._match(f, q)]}
        return _Req(run)

    def create(self, body: dict[str, Any], media_body: Any = None, fields: str = "", **_: Any):
        def run():
            with _lock:
                fid = uuid.uuid4().hex[:16]
                data = _media_bytes(media_body)
                mime = body.get("mimeType") or getattr(media_body, "mimetype", lambda: "application/octet-stream")()
                self.files_by_id[fid] = {
                    "id": fid, "name": body["name"], "mimeType": mime, "parents": list(body.get("parents", [])),
                    "trashed": False, "size": str(len(data)), "createdTime": "2027-03-12T18:00:00Z",
                    "md5Checksum": hashlib.md5(data, usedforsecurity=False).hexdigest(),
                    "webViewLink": f"https://docs.example/fake/{fid}",
                }
                self.blobs[fid] = data
                if mime == "application/vnd.google-apps.spreadsheet":
                    self.sheets_data[fid] = []
                self._log("create", id=fid, name=body["name"], mimeType=mime, parents=body.get("parents"),
                          bytes=len(data))
                self._save()
                return dict(self.files_by_id[fid])
        return _Req(run)

    def update(self, fileId: str, body: dict[str, Any] | None = None, media_body: Any = None,  # noqa: N803
               addParents: str | None = None, removeParents: str | None = None, fields: str = "", **_: Any):  # noqa: N803
        def run():
            with _lock:
                f = self.files_by_id[fileId]
                if body:
                    f.update({k: v for k, v in body.items() if k in ("name", "trashed")})
                if media_body is not None:
                    self.blobs[fileId] = _media_bytes(media_body)
                if removeParents:
                    f["parents"] = [p for p in f["parents"] if p not in removeParents.split(",")]
                if addParents:
                    f["parents"].append(addParents)
                self._log("update", id=fileId, body=body, addParents=addParents, media=media_body is not None)
                self._save()
                return dict(f)
        return _Req(run)

    def get(self, fileId: str, fields: str = "", **_: Any):  # noqa: N803
        return _Req(lambda: dict(self.files_by_id[fileId]))

    def get_media(self, fileId: str, **_: Any):  # noqa: N803
        return _Req(lambda: self.blobs[fileId], fake_bytes=self.blobs[fileId])

    # --- Sheets API surface ---
    def spreadsheets(self) -> FakeDrive:
        return self

    def values(self) -> _Values:
        return _Values(self)


class _Values:
    def __init__(self, d: FakeDrive):
        self.d = d

    def get(self, spreadsheetId: str, range: str):  # noqa: N803, A002
        return _Req(lambda: {"values": [[r[0]] for r in self.d.sheets_data.get(spreadsheetId, []) if r]})

    def update(self, spreadsheetId: str, range: str, valueInputOption: str, body: dict[str, Any]):  # noqa: N803, A002
        def run():
            with _lock:
                rows = self.d.sheets_data.setdefault(spreadsheetId, [])
                start = int(re.sub(r"\D", "", range) or 1) - 1
                for i, line in enumerate(body["values"]):
                    while len(rows) <= start + i:
                        rows.append([])
                    rows[start + i] = list(line)
                self.d._log("sheet.update", id=spreadsheetId, range=range)
                self.d._save()
                return {}
        return _Req(run)

    def append(self, spreadsheetId: str, range: str, valueInputOption: str, body: dict[str, Any], **_: Any):  # noqa: N803, A002
        def run():
            with _lock:
                self.d.sheets_data.setdefault(spreadsheetId, []).extend(list(v) for v in body["values"])
                self.d._log("sheet.append", id=spreadsheetId)
                self.d._save()
                return {}
        return _Req(run)
