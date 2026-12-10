"""Time helpers. Every payment time must carry a timezone (Africa/Cairo)."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

CAIRO_TZ = ZoneInfo("Africa/Cairo")


class NaiveDatetimeError(ValueError):
    """Raised when a datetime has no timezone, so its day is ambiguous."""


def require_aware(value: datetime) -> datetime:
    """Return value unchanged if it has a timezone, otherwise raise."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise NaiveDatetimeError(
            "datetime must include a timezone, such as Africa/Cairo"
        )
    return value


def cairo_date(value: datetime) -> date:
    """Return the calendar date of value in Cairo time."""
    return require_aware(value).astimezone(CAIRO_TZ).date()


def promotion_covers(paid_at: datetime, start: date, end: date) -> bool:
    """True when paid_at falls on a Cairo day from start to end, inclusive."""
    return start <= cairo_date(paid_at) <= end
