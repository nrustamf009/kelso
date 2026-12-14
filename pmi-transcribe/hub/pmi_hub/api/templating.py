from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi.templating import Jinja2Templates

from ..pipeline.transcript import fmt_ts

WEB = Path(__file__).resolve().parents[1] / "web"


def _event(_request) -> dict:
    from ..context import get_context

    return {"event": get_context().event}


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
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    return f"{s // 3600}h ago"


templates.env.filters["ts"] = fmt_ts
templates.env.filters["local"] = local_time
templates.env.filters["ago"] = ago
