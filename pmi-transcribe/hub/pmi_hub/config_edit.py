"""Edit the event configuration from the admin page (so the whole event can be run from a phone).

Writes `config/schedule.csv` and `config/rooms.yaml` atomically and keeps every previous version in
`config/.history/`. Callers audit the change and reload the event.
"""

from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path

import yaml

from .config import Consent, EventConfig, Room, ScheduleEntry, Speaker
from .db.models import utcnow

FIELDS = ["room", "start", "end", "title", "speakers", "consent_recording", "consent_ai_processing",
          "consent_publish_quotes", "consent_publish_full", "diarization"]
ROOM_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,19}$")


class ConfigError(ValueError):
    pass


def _atomic_write(path: Path, text: str) -> None:
    if path.exists():
        hist = path.parent / ".history"
        hist.mkdir(exist_ok=True)
        stamp = utcnow().strftime("%Y%m%dT%H%M%S%fZ")
        (hist / f"{path.stem}-{stamp}{path.suffix}").write_bytes(path.read_bytes())
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _yn(v: bool) -> str:
    return "yes" if v else "no"


def entry_row(e: ScheduleEntry) -> dict[str, str]:
    return {
        "room": e.room, "start": e.start.strftime("%Y-%m-%d %H:%M"), "end": e.end.strftime("%Y-%m-%d %H:%M"),
        "title": e.title, "speakers": "; ".join(s.label() for s in e.speakers),
        "consent_recording": _yn(e.consent.recording), "consent_ai_processing": _yn(e.consent.ai_processing),
        "consent_publish_quotes": _yn(e.consent.publish_quotes), "consent_publish_full": _yn(e.consent.publish_full),
        "diarization": e.diarization,
    }


def write_schedule(config_dir: Path, entries: list[ScheduleEntry]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n")
    w.writeheader()
    for e in sorted(entries, key=lambda x: (x.start, x.room)):
        w.writerow(entry_row(e))
    _atomic_write(config_dir / "schedule.csv", buf.getvalue())


@dataclass
class TalkForm:
    room: str
    day: str  # YYYY-MM-DD
    start: str  # HH:MM
    end: str
    title: str
    speakers: str  # one per line or ';'-separated, "Name (Company)"
    consent: Consent
    diarization: str = "auto"

    def to_entry(self, event: EventConfig) -> ScheduleEntry:
        try:
            room = event.room(self.room)
        except KeyError as e:
            raise ConfigError(str(e)) from e
        try:
            d = date.fromisoformat(self.day.strip())
            t0, t1 = time.fromisoformat(self.start.strip()), time.fromisoformat(self.end.strip())
        except ValueError as e:
            raise ConfigError("Date must be YYYY-MM-DD and times HH:MM.") from e
        start = datetime.combine(d, t0, tzinfo=event.tz)
        end = datetime.combine(d, t1, tzinfo=event.tz)
        if end <= start:
            raise ConfigError("The talk must end after it starts.")
        title = " ".join(self.title.split())
        if not title or len(title) > 200:
            raise ConfigError("Title is required (max 200 characters).")
        speakers = tuple(Speaker.parse(s) for s in re.split(r"[;\n]", self.speakers) if s.strip())
        if self.diarization not in ("auto", "on", "off"):
            raise ConfigError("Speaker separation must be auto, on or off.")
        return ScheduleEntry(room=room.id, start=start, end=end, title=title, speakers=speakers,
                             consent=self.consent, diarization=self.diarization)


def upsert_talk(config_dir: Path, event: EventConfig, form: TalkForm, original_key: str | None) -> ScheduleEntry:
    """Add a talk, or replace the one with `original_key`. Refuses overlapping talks in the same room."""
    new = form.to_entry(event)
    others = [e for e in event.schedule if e.key != original_key]
    if original_key and len(others) == len(event.schedule):
        raise ConfigError("That talk no longer exists: reload the page.")
    for e in others:
        if e.room == new.room and e.start < new.end and new.start < e.end:
            raise ConfigError(f"Overlaps “{e.title}” ({e.start:%H:%M}–{e.end:%H:%M}) in the same room.")
    write_schedule(config_dir, [*others, new])
    return new


def delete_talk(config_dir: Path, event: EventConfig, key: str) -> ScheduleEntry:
    gone = next((e for e in event.schedule if e.key == key), None)
    if gone is None:
        raise ConfigError("That talk no longer exists: reload the page.")
    write_schedule(config_dir, [e for e in event.schedule if e.key != key])
    return gone


def write_rooms(config_dir: Path, rooms: list[Room]) -> None:
    data = {"rooms": [{"id": r.id, "name": r.name} for r in rooms]}
    _atomic_write(config_dir / "rooms.yaml",
                  "# Rooms or offices that record. Edited from the admin page.\n"
                  + yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


def upsert_room(config_dir: Path, event: EventConfig, room_id: str, name: str) -> Room:
    room_id, name = room_id.strip(), " ".join(name.split())
    if not ROOM_ID_RE.match(room_id):
        raise ConfigError("Room code: 1–20 letters, digits, spaces, - or _.")
    if not name or len(name) > 60:
        raise ConfigError("Room name is required (max 60 characters).")
    rooms = list(event.rooms)
    for i, r in enumerate(rooms):
        if r.id.lower() == room_id.lower():
            rooms[i] = Room(r.id, name)  # rename; the code stays (devices and talks refer to it)
            write_rooms(config_dir, rooms)
            return rooms[i]
    room = Room(room_id, name)
    write_rooms(config_dir, [*rooms, room])
    return room
