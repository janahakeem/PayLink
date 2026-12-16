from datetime import date, datetime
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")


class Promotion:
    """Zero-fee period for one biller, in Africa/Cairo time."""

    def __init__(self, biller: str, start: date, end: date) -> None:
        self._biller = biller
        self._start = start
        self._end = end

    def is_active(self, paid_at: datetime) -> bool:
        paid_date = paid_at.astimezone(CAIRO).date()
        return self._start <= paid_date <= self._end

    def applies_to(self, biller: str, paid_at: datetime) -> bool:
        return biller.strip().upper() == self._biller.strip().upper() and self.is_active(paid_at)
