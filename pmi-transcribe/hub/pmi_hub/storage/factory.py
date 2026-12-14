from __future__ import annotations

import threading
from typing import Any

from .base import StorageBackend

_cache: dict[str, StorageBackend] = {}
_lock = threading.Lock()


def create_storage(settings: Any) -> StorageBackend:
    key = f"{settings.storage_backend}|{settings.data_dir}"
    with _lock:
        if key in _cache:
            return _cache[key]
        if settings.storage_backend == "local":
            from .local import LocalStorage

            st: StorageBackend = LocalStorage(settings.data_dir / "drive", settings.base_url)
        elif settings.storage_backend == "dry_run":
            from .fake_google import FakeDrive
            from .google_drive import GoogleDriveStorage

            fake = FakeDrive(settings.data_dir / "dry_run_drive.json", settings.data_dir / "dry_run_drive.log.jsonl")
            st = GoogleDriveStorage(fake, fake, shared_drive_id=fake.shared_drive_id)
        elif settings.storage_backend == "google_drive":
            from .google_drive import GoogleDriveStorage, build_google_services

            drive, sheets = build_google_services(settings)
            st = GoogleDriveStorage(drive, sheets, shared_drive_id=settings.google_shared_drive_id,
                                    root_folder_id=settings.google_root_folder_id,
                                    index_sheet_id=settings.google_index_sheet_id)
        else:  # pragma: no cover
            raise ValueError(settings.storage_backend)
        _cache[key] = st
        return st


def reset_storage_cache() -> None:
    with _lock:
        _cache.clear()
