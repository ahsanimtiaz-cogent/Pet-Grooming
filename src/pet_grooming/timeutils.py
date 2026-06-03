"""Timezone-aware ISO helpers shared by the sheets, calendar, and slot logic.

All datetimes that cross a boundary (sheet cell, calendar event, tool result)
are timezone-aware ISO-8601 strings, e.g. ``2026-06-10T14:00:00+05:00``.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo


def tz(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("UTC")


def now(tz_name: str = "Asia/Karachi") -> datetime:
    return datetime.now(tz(tz_name))


def now_iso(tz_name: str = "Asia/Karachi") -> str:
    return now(tz_name).replace(microsecond=0).isoformat()


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        # tolerate a trailing Z
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None


def to_iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def at(date_iso: str, hour: int, minute: int, tz_name: str) -> datetime:
    """A timezone-aware datetime for ``date_iso`` (YYYY-MM-DD) at hour:minute."""
    d = datetime.strptime(date_iso[:10], "%Y-%m-%d").date()
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=tz(tz_name))


def add_minutes(dt: datetime, minutes: int) -> datetime:
    return dt + timedelta(minutes=minutes)


def date_only(value: str) -> str:
    return value[:10] if value else ""
