"""Times for people: stored in UTC, shown in the local time of the
installation (HEFTPILOT_ZEITZONE, default Europe/Berlin)."""
from datetime import datetime, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

from heftpilot_server.config import einstellungen


@lru_cache
def zone() -> ZoneInfo:
    return ZoneInfo(einstellungen().zeitzone)


def ortszeit(t: datetime | None) -> datetime | None:
    """[t] in local time; naive values (SQLite) count as UTC."""
    if t is None:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(zone())


def zeit_text(t: datetime | None, muster: str = "%d.%m.%Y %H:%M", leer: str = "") -> str:
    """For pages and messages: 13.10.2026 10:41 (local time)."""
    o = ortszeit(t)
    return o.strftime(muster) if o else leer
