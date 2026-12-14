"""End-to-end check of the Google Drive path: Inbox -> session -> Review Google Doc -> Index row.

    cd hub
    uv run python ../scripts/google_e2e.py --dry-run          # no Google access needed (in-memory Drive)
    uv run python ../scripts/google_e2e.py                    # real Shared Drive from .env, test folder
    uv run python ../scripts/google_e2e.py --cleanup          # same, then trash what it created

Uses the bundled synthetic fixture and the fake ASR/DEMO LLM, so it tests Google plumbing only (fast).
Writes into a separate event folder "E2E-TEST <timestamp>" and Inbox/Room A on the configured drive.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hub"))

from pmi_hub.context import build_context, set_context  # noqa: E402
from pmi_hub.settings import PROJECT_ROOT, Settings  # noqa: E402

FIX = PROJECT_ROOT / "hub" / "tests" / "fixtures" / "talk_two_voices.m4a"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="use the in-memory fake Drive")
    p.add_argument("--cleanup", action="store_true", help="trash the files created by this run")
    args = p.parse_args(argv)

    tmp = Path(tempfile.mkdtemp(prefix="pmi-e2e-"))
    env = {"HUB_DATA_DIR": str(tmp / "data"), "ASR_ENGINE": "fake", "LLM_BACKEND": "fake",
           "HUB_RUN_WORKERS": "false"}
    if args.dry_run:
        env["STORAGE_BACKEND"] = "dry_run"
    settings = Settings(**env)
    if settings.storage_backend == "local":
        print("STORAGE_BACKEND is 'local' in .env: set google_drive (or pass --dry-run).")
        return 2
    ctx = build_context(settings, fake_diarization=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    ctx.event.drive_event_folder = f"E2E-TEST {stamp}"
    set_context(ctx)
    st = ctx.storage()
    print(f"Storage: {settings.storage_backend}  event folder: {ctx.event.drive_event_folder}")

    # 1) drop the fixture into Inbox/Room A like a volunteer would (name carries the schedule time)
    name = f"2027-03-12_0904_e2e-{stamp}.m4a"
    upload = tmp / name
    shutil.copyfile(FIX, upload)
    ref = st.put_file(("Inbox", "Room A"), name, upload.read_bytes(), "audio/mp4")
    from pmi_hub.inbox.watcher import cache_path

    local = cache_path(ctx, ref.id, name)
    local.parent.mkdir(parents=True, exist_ok=True)
    for ext in (".asr.json", ".diar.json"):
        shutil.copyfile(FIX.with_suffix(ext), local.with_suffix(ext))
    print(f"1. uploaded to Inbox/Room A: {ref.url}")

    from pmi_hub.inbox.watcher import poll_once
    from pmi_hub.jobs.worker import drain
    from pmi_hub.sessions import get_session

    created = poll_once(ctx)
    assert len(created) == 1, f"expected 1 new session, got {created}"
    drain(ctx)
    s = get_session(ctx, created[0])
    print(f"2. session {s.id}: {s.display_status}  review doc: {s.review_url}  private doc: {s.private_url}")
    assert s.display_status == "DRAFT_IN_DOCS", s.error

    # 2) the same file again must not create a second session
    ref2 = st.put_file(("Inbox", "Room A"), f"copy-{name}", upload.read_bytes(), "audio/mp4")
    again = poll_once(ctx)
    assert again == [], f"duplicate created sessions {again}"
    print("3. re-upload of the same file: no duplicate ✔")

    if args.cleanup:
        for fid in (s.review_doc_id, s.private_doc_id):
            if fid:
                st.delete(fid)
        print("4. cleanup: review and private docs trashed (Inbox/_processed keeps the two uploads; "
              f"delete them and the '{ctx.event.drive_event_folder}' folder by hand). Upload ids: {ref.id}, {ref2.id}")
    print("GOOGLE E2E OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
