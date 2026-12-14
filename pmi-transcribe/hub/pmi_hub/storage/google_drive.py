"""Google Drive / Docs / Sheets backend.

* Google Docs are created by uploading HTML with mimeType `application/vnd.google-apps.document`:
  Drive converts it. Simpler than building documents with the Docs API.
* Preferred: a Shared Drive of the chapter + a service account (Content manager). A service account has
  no "My Drive" quota, so it must write into a Shared Drive.
* Fallback: a normal Google account with OAuth (desktop flow, token stored on the hub only).
* Scope is full `drive` because the hub must read files volunteers drop into Inbox via the Drive app
  (`drive.file` would only see files the hub created itself).
"""

from __future__ import annotations

import io
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from .base import INBOX, INDEX_COLUMNS, PROCESSED, FileRef, InboxItem, StorageBackend

log = logging.getLogger(__name__)

FOLDER = "application/vnd.google-apps.folder"
GDOC = "application/vnd.google-apps.document"
GSHEET = "application/vnd.google-apps.spreadsheet"
SCOPES = ["https://www.googleapis.com/auth/drive", "https://www.googleapis.com/auth/spreadsheets"]


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'")


def _media(data: bytes, mime: str):
    from googleapiclient.http import MediaIoBaseUpload

    return MediaIoBaseUpload(io.BytesIO(data), mimetype=mime, resumable=len(data) > 5 * 1024 * 1024)


class GoogleDriveStorage(StorageBackend):
    name = "google_drive"

    def __init__(self, drive: Any, sheets: Any, *, shared_drive_id: str = "", root_folder_id: str = "",
                 index_sheet_id: str = ""):
        self.drive = drive
        self.sheets = sheets
        self.shared_drive_id = shared_drive_id
        self.root_id = root_folder_id or shared_drive_id or "root"
        self.index_sheet_id = index_sheet_id
        self._folders: dict[tuple[str, ...], str] = {}

    # --- helpers -----------------------------------------------------------------------------
    def _list_kwargs(self) -> dict[str, Any]:
        kw: dict[str, Any] = {"supportsAllDrives": True, "includeItemsFromAllDrives": True}
        if self.shared_drive_id:
            kw.update(corpora="drive", driveId=self.shared_drive_id)
        return kw

    def _find(self, parent: str, name: str, mime: str | None = None) -> dict[str, Any] | None:
        q = f"name = '{_q(name)}' and '{parent}' in parents and trashed = false"
        if mime:
            q += f" and mimeType = '{mime}'"
        res = self.drive.files().list(q=q, fields="files(id,name,webViewLink,parents)", pageSize=10,
                                      **self._list_kwargs()).execute()
        files = res.get("files", [])
        return files[0] if files else None

    def _folder(self, parts: tuple[str, ...]) -> str:
        if not parts:
            return self.root_id
        if parts in self._folders:
            return self._folders[parts]
        parent = self._folder(parts[:-1])
        found = self._find(parent, parts[-1], FOLDER)
        if found:
            fid = found["id"]
        else:
            fid = self.drive.files().create(
                body={"name": parts[-1], "mimeType": FOLDER, "parents": [parent]},
                fields="id", supportsAllDrives=True,
            ).execute()["id"]
        self._folders[parts] = fid
        return fid

    @staticmethod
    def _ref(meta: dict[str, Any]) -> FileRef:
        url = meta.get("webViewLink") or f"https://drive.google.com/open?id={meta['id']}"
        return FileRef(id=meta["id"], url=url, name=meta.get("name", ""))

    # --- StorageBackend ------------------------------------------------------------------------
    def put_doc(self, folder, title, html, existing_id=None):
        media = _media(html.encode("utf-8"), "text/html")
        if existing_id:
            try:
                meta = self.drive.files().update(
                    fileId=existing_id, body={"name": title}, media_body=media,
                    fields="id,name,webViewLink", supportsAllDrives=True,
                ).execute()
                return self._ref(meta)
            except Exception:  # deleted by someone -> create a new one
                log.warning("doc %s not updatable, creating a new one", existing_id)
                media = _media(html.encode("utf-8"), "text/html")
        meta = self.drive.files().create(
            body={"name": title, "mimeType": GDOC, "parents": [self._folder(folder)]},
            media_body=media, fields="id,name,webViewLink", supportsAllDrives=True,
        ).execute()
        return self._ref(meta)

    def put_file(self, folder, name, data, mime):
        parent = self._folder(folder)
        existing = self._find(parent, name)
        if existing:
            meta = self.drive.files().update(fileId=existing["id"], media_body=_media(data, mime),
                                              fields="id,name,webViewLink", supportsAllDrives=True).execute()
        else:
            meta = self.drive.files().create(body={"name": name, "parents": [parent]},
                                              media_body=_media(data, mime),
                                              fields="id,name,webViewLink", supportsAllDrives=True).execute()
        return self._ref(meta)

    def move(self, file_id, folder):
        meta = self.drive.files().get(fileId=file_id, fields="parents", supportsAllDrives=True).execute()
        meta = self.drive.files().update(
            fileId=file_id, addParents=self._folder(folder), removeParents=",".join(meta.get("parents", [])),
            fields="id,name,webViewLink", supportsAllDrives=True,
        ).execute()
        return self._ref(meta)

    def delete(self, file_id):
        self.drive.files().update(fileId=file_id, body={"trashed": True}, supportsAllDrives=True).execute()

    def list_inbox(self, room_name):
        parent = self._folder((INBOX, room_name))
        q = (f"'{parent}' in parents and trashed = false and mimeType != '{FOLDER}' "
             "and not mimeType contains 'application/vnd.google-apps'")
        items: list[InboxItem] = []
        token = None
        while True:
            res = self.drive.files().list(
                q=q, fields="nextPageToken, files(id,name,size,md5Checksum,createdTime)", pageSize=100,
                pageToken=token, **self._list_kwargs(),
            ).execute()
            for f in res.get("files", []):
                created = f.get("createdTime")
                items.append(InboxItem(
                    id=f["id"], name=f["name"], size=int(f.get("size", 0)), md5=f.get("md5Checksum", ""),
                    created=datetime.fromisoformat(created.replace("Z", "+00:00")) if created else None,
                    room_name=room_name,
                ))
            token = res.get("nextPageToken")
            if not token:
                return items

    def download(self, file_id, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = self.drive.files().get_media(fileId=file_id, supportsAllDrives=True)
        if hasattr(req, "fake_bytes"):
            dest.write_bytes(req.fake_bytes)
            return dest
        from googleapiclient.http import MediaIoBaseDownload

        with dest.open("wb") as fh:
            dl = MediaIoBaseDownload(fh, req, chunksize=8 * 1024 * 1024)
            done = False
            while not done:
                _status, done = dl.next_chunk(num_retries=3)
        return dest

    def mark_processed(self, file_id):
        self.move(file_id, (INBOX, PROCESSED))

    def purge_processed(self, before):
        parent = self._folder((INBOX, PROCESSED))
        res = self.drive.files().list(q=f"'{parent}' in parents and trashed = false",
                                      fields="files(id,createdTime)", pageSize=1000, **self._list_kwargs()).execute()
        n = 0
        for f in res.get("files", []):
            created = f.get("createdTime")
            if created and datetime.fromisoformat(created.replace("Z", "+00:00")) < before:
                self.delete(f["id"])
                n += 1
        return n

    def _index_id(self, event_folder: str) -> str:
        if self.index_sheet_id:
            return self.index_sheet_id
        parent = self._folder((event_folder,))
        found = self._find(parent, "Index", GSHEET)
        if found:
            self.index_sheet_id = found["id"]
        else:
            self.index_sheet_id = self.drive.files().create(
                body={"name": "Index", "mimeType": GSHEET, "parents": [parent]}, fields="id",
                supportsAllDrives=True,
            ).execute()["id"]
        return self.index_sheet_id

    def upsert_index(self, event_folder, row):
        sid = self._index_id(event_folder)
        values = self.sheets.spreadsheets().values()
        col_a = values.get(spreadsheetId=sid, range="A:A").execute().get("values", [])
        line = [str(row.get(k, "") or "") for k in INDEX_COLUMNS]
        if not col_a:
            values.update(spreadsheetId=sid, range="A1", valueInputOption="RAW",
                          body={"values": [INDEX_COLUMNS, line]}).execute()
            return
        for i, cell in enumerate(col_a, start=1):
            if cell and cell[0] == str(row["session_id"]):
                values.update(spreadsheetId=sid, range=f"A{i}", valueInputOption="RAW",
                              body={"values": [line]}).execute()
                return
        values.append(spreadsheetId=sid, range="A1", valueInputOption="RAW", insertDataOption="INSERT_ROWS",
                      body={"values": [line]}).execute()


def build_google_services(settings: Any) -> tuple[Any, Any]:
    """Real Drive and Sheets clients from the service account or the stored OAuth token."""
    from googleapiclient.discovery import build

    if settings.google_auth_mode == "service_account":
        from google.oauth2 import service_account

        if not settings.google_service_account_file or not Path(settings.google_service_account_file).exists():
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_FILE is not set or missing. See scripts/setup_google.md")
        creds = service_account.Credentials.from_service_account_file(
            str(settings.google_service_account_file), scopes=SCOPES)
    else:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials

        token = settings.google_oauth_token_file
        if not token or not Path(token).exists():
            raise RuntimeError("No OAuth token yet. Run `make google-login`. See scripts/setup_google.md")
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
        if not creds.valid and creds.refresh_token:
            creds.refresh(Request())
            Path(token).write_text(creds.to_json())
    drive = build("drive", "v3", credentials=creds, cache_discovery=False)
    sheets = build("sheets", "v4", credentials=creds, cache_discovery=False)
    return drive, sheets


def oauth_login(settings: Any) -> Path:
    """Desktop OAuth flow for a normal Google account (opens a browser once on the hub)."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    client = settings.google_oauth_client_file
    if not client or not Path(client).exists():
        raise RuntimeError("GOOGLE_OAUTH_CLIENT_FILE is not set. See scripts/setup_google.md")
    flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    token = Path(settings.google_oauth_token_file or settings.data_dir / "google_token.json")
    token.write_text(creds.to_json())
    token.chmod(0o600)
    return token
