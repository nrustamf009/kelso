from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates

from ..pipeline.transcript import fmt_ts
from .icons import icon
from .ui import status_view

WEB = Path(__file__).resolve().parents[1] / "web"


def _event(_request) -> dict:
    from ..context import get_context

    ctx = get_context()
    return {"event": ctx.event, "open_demo": ctx.settings.open_demo}


templates = Jinja2Templates(directory=str(WEB / "templates"), context_processors=[_event])


def local_time(dt: datetime | None, fmt: str = "%a %H:%M") -> str:
    if dt is None:
        return "—"
    from ..context import get_context

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(get_context().event.tz).strftime(fmt)


def ago(dt: datetime | None) -> str:
    if dt is None:
        return "never"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    s = int((datetime.now(UTC) - dt).total_seconds())
    if s < 10:
        return "just now"
    if s < 60:
        return f"{s} s ago"
    if s < 3600:
        return f"{s // 60} min ago"
    if s < 86400:
        return f"{s // 3600} h ago"
    return f"{s // 86400} d ago"


templates.env.filters["ts"] = fmt_ts
templates.env.filters["local"] = local_time
templates.env.filters["ago"] = ago
templates.env.globals["sv"] = status_view
templates.env.globals["icon"] = icon


def room_name(room_id: str) -> str:
    from ..context import get_context

    try:
        return get_context().event.room(room_id).name
    except KeyError:
        return room_id


templates.env.filters["roomname"] = room_name


def duration(seconds: float | None) -> str:
    s = int(seconds or 0)
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60:02d} s" if s < 600 else f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60:02d} min"


templates.env.filters["dur"] = duration
