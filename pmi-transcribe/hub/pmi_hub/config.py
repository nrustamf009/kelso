"""Event, rooms, schedule and glossary configuration (files in `config/`)."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

YES = {"yes", "y", "true", "1", "x"}


@dataclass(frozen=True)
class Room:
    id: str
    name: str


@dataclass(frozen=True)
class Speaker:
    name: str
    company: str = ""

    @staticmethod
    def parse(raw: str) -> Speaker:
        raw = raw.strip()
        if raw.endswith(")") and "(" in raw:
            name, _, company = raw[:-1].partition("(")
            return Speaker(name.strip(), company.strip())
        return Speaker(raw)

    def label(self) -> str:
        return f"{self.name} ({self.company})" if self.company else self.name


@dataclass(frozen=True)
class Consent:
    recording: bool = False
    ai_processing: bool = False
    publish_quotes: bool = False
    publish_full: bool = False

    @property
    def any_publish(self) -> bool:
        return self.publish_quotes or self.publish_full


@dataclass(frozen=True)
class ScheduleEntry:
    room: str
    start: datetime  # aware, event timezone
    end: datetime
    title: str
    speakers: tuple[Speaker, ...]
    consent: Consent
    diarization: str = "auto"

    @property
    def key(self) -> str:
        return f"{self.room}|{self.start.isoformat()}"


@dataclass
class Glossary:
    terms: list[str] = field(default_factory=list)
    replacements: dict[str, str] = field(default_factory=dict)

    def merged(self, extra_terms: list[str]) -> Glossary:
        seen = {t.lower() for t in self.terms}
        terms = list(self.terms) + [t for t in extra_terms if t and t.lower() not in seen]
        return Glossary(terms=terms, replacements=dict(self.replacements))


@dataclass
class EventConfig:
    name: str
    slug: str
    timezone: str
    drive_event_folder: str
    no_recording_consent: str
    rooms: list[Room]
    schedule: list[ScheduleEntry]
    glossary: Glossary

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def room(self, room_id: str) -> Room:
        for r in self.rooms:
            if r.id.lower() == room_id.lower() or r.name.lower() == room_id.lower():
                return r
        raise KeyError(f"Unknown room: {room_id!r}. Known: {[r.id for r in self.rooms]}")

    def find_session(self, room_id: str, when: datetime, slack_minutes: int = 15) -> ScheduleEntry | None:
        """Scheduled talk in `room_id` covering `when` (aware), with some slack around the edges."""
        from datetime import timedelta

        when = when.astimezone(self.tz)
        slack = timedelta(minutes=slack_minutes)
        best: tuple[float, ScheduleEntry] | None = None
        for e in self.schedule:
            if e.room.lower() != room_id.lower():
                continue
            if e.start - slack <= when <= e.end + slack:
                dist = abs((when - e.start).total_seconds())
                if best is None or dist < best[0]:
                    best = (dist, e)
        return best[1] if best else None


def _yes(v: str | None) -> bool:
    return (v or "").strip().lower() in YES


def load_schedule(path: Path, tz: ZoneInfo) -> list[ScheduleEntry]:
    if not path.exists():
        return []
    out: list[ScheduleEntry] = []
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row.get("room"):
                continue
            speakers = tuple(Speaker.parse(s) for s in (row.get("speakers") or "").split(";") if s.strip())
            out.append(
                ScheduleEntry(
                    room=row["room"].strip(),
                    start=datetime.fromisoformat(row["start"].strip()).replace(tzinfo=tz),
                    end=datetime.fromisoformat(row["end"].strip()).replace(tzinfo=tz),
                    title=row.get("title", "").strip(),
                    speakers=speakers,
                    consent=Consent(
                        recording=_yes(row.get("consent_recording")),
                        ai_processing=_yes(row.get("consent_ai_processing")),
                        publish_quotes=_yes(row.get("consent_publish_quotes")),
                        publish_full=_yes(row.get("consent_publish_full")),
                    ),
                    diarization=(row.get("diarization") or "auto").strip() or "auto",
                )
            )
    return out


def load_glossary(path: Path) -> Glossary:
    if not path.exists():
        return Glossary()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Glossary(
        terms=[str(t) for t in data.get("terms") or []],
        replacements={str(k): str(v) for k, v in (data.get("replacements") or {}).items()},
    )


def load_event(config_dir: Path) -> EventConfig:
    ev = yaml.safe_load((config_dir / "event.yaml").read_text(encoding="utf-8")) or {}
    rooms_raw = yaml.safe_load((config_dir / "rooms.yaml").read_text(encoding="utf-8")) or {}
    tz = ZoneInfo(ev.get("timezone", "America/Vancouver"))
    return EventConfig(
        name=ev.get("name", "Event"),
        slug=ev.get("slug", "event"),
        timezone=str(tz),
        drive_event_folder=ev.get("drive_event_folder", ev.get("name", "Event")),
        no_recording_consent=ev.get("no_recording_consent", "archive_only"),
        rooms=[Room(id=str(r["id"]), name=str(r.get("name", r["id"]))) for r in rooms_raw.get("rooms", [])],
        schedule=load_schedule(config_dir / "schedule.csv", tz),
        glossary=load_glossary(config_dir / "glossary.yaml"),
    )
