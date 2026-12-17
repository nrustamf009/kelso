"""Stage 11: the chapter's own phones and browsers.

iPhone Safari's MediaRecorder writes fragmented MP4 (AAC): the first time slice carries the header, later slices
only movie fragments. Android Chrome writes WebM/Opus the same way. The hub joins the slices byte for byte; these
tests cut real files of both kinds at arbitrary byte offsets (as the phone's timer does) and check that the joined
talk decodes to its full length, including a talk that was interrupted and continued.
"""

from __future__ import annotations

import hashlib
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from pmi_hub.api.app import app
from pmi_hub.api.recordings import assemble_recording
from pmi_hub.db.engine import db_session
from pmi_hub.db.models import Recording
from pmi_hub.pipeline import audio

from .conftest import TALK
from .test_stage4_hub_api import KEY_A, pair_device

FORMATS = {
    # what iPhone Safari's MediaRecorder produces with a timeslice
    "audio/mp4": ["-c:a", "aac", "-b:a", "64k", "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof",
                  "-frag_duration", "1000000"],
    # what Android Chrome produces
    "audio/webm": ["-c:a", "libopus", "-b:a", "64k", "-f", "webm"],
}


def phone_stream(tmp: Path, mime: str, start: float, length: float) -> bytes:
    out = tmp / f"phone-{uuid.uuid4().hex[:6]}"
    subprocess.run([audio.require_ffmpeg(), "-loglevel", "error", "-ss", str(start), "-t", str(length), "-i", str(TALK),
                    "-ac", "1", *FORMATS[mime], str(out)], check=True)
    return out.read_bytes()


def slices(data: bytes, n: int) -> list[bytes]:
    """Cut at uneven byte offsets, like a recorder timer that knows nothing about the container."""
    cuts = sorted({len(data) * (i * 7 % 11 + i * 3) // (11 + n * 3) for i in range(1, n)} | {0, len(data)})
    return [data[a:b] for a, b in zip(cuts, cuts[1:], strict=False) if b > a]


def send(c: TestClient, token: str, mime: str, parts: list[bytes], group: str) -> str:
    rid = str(uuid.uuid4())
    h = {"Authorization": f"Bearer {token}"}
    body = {"schedule_key": KEY_A, "mime": mime, "kind": "stream", "group_id": group}
    assert c.put(f"/api/recordings/{rid}", json=body, headers=h).status_code == 201
    for seq, data in enumerate(parts):
        r = c.put(f"/api/recordings/{rid}/chunks/{seq}", content=data,
                  headers={**h, "X-Chunk-Sha256": hashlib.sha256(data).hexdigest()})
        assert r.status_code == 201, r.text
    return rid


@pytest.mark.parametrize("mime", ["audio/mp4", "audio/webm"])
def test_phone_browser_streams_join_into_one_talk(ctx, tmp_path, mime):
    with TestClient(app(ctx)) as c:
        token = pair_device(c, "A")
        group = str(uuid.uuid4())
        # the talk is interrupted after 20 s (screen locked) and continued for 25 s
        a = slices(phone_stream(tmp_path, mime, 0, 20), 9)
        b = slices(phone_stream(tmp_path, mime, 21, 25), 7)
        first, second = send(c, token, mime, a, group), send(c, token, mime, b, group)
        h = {"Authorization": f"Bearer {token}"}
        for rid, parts in ((first, a), (second, b)):
            r = c.post(f"/api/recordings/{rid}/finalize", json={"chunk_count": len(parts)}, headers=h)
            assert r.status_code == 200, r.text
        with db_session(ctx.db) as db:
            sids = {r.session_id for r in db.exec(select(Recording))}
        assert len(sids) == 1, "both parts belong to the same talk"
        sid = assemble_recording(ctx, second)
    src = next(ctx.workspace(sid).glob("source.*"))
    wav = audio.normalize(src, tmp_path / "joined.wav")
    assert audio.probe_duration(wav) == pytest.approx(45, abs=1.5)
