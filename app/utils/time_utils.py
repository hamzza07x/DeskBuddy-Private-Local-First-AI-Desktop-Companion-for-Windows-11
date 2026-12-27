"""Local-time helpers. DeskBuddy stores local naive ISO timestamps."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta


def now_local() -> datetime:
    return datetime.now().replace(microsecond=0)


def to_iso(value: datetime) -> str:
    return value.replace(microsecond=0).isoformat(timespec="seconds")


def from_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def day_bounds(day: date | datetime | str) -> tuple[datetime, datetime]:
    if isinstance(day, str):
        d = date.fromisoformat(day[:10])
    elif isinstance(day, datetime):
        d = day.date()
    else:
        d = day
    start = datetime.combine(d, time.min)
    return start, start + timedelta(days=1)


def parse_hhmm(value: str) -> time:
    hours, minutes = value.strip().split(":", 1)
    return time(int(hours), int(minutes))


def combine_local(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, parse_hhmm(hhmm))


def format_duration(seconds: float | int | None) -> str:
    """Human-friendly compact duration, e.g. '1h 12m' or '4m'."""
    total = max(0, int(round(seconds or 0)))
    hours, rem = divmod(total, 3600)
    minutes = rem // 60
    if hours and minutes:
        return f"{hours}h {minutes:02d}m"
    if hours:
        return f"{hours}h"
    if minutes:
        return f"{minutes}m"
    return f"{total}s"


def format_minutes(minutes: float | int | None) -> str:
    return format_duration((minutes or 0) * 60)


def in_time_window(now: time, start: time, end: time) -> bool:
    """Return True when ``now`` falls inside [start, end], supporting overnight."""
    if start == end:
        return False
    if start < end:
        return start <= now <= end
    return now >= start or now <= end
