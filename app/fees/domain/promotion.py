from datetime import date, datetime


class Promotion:
    """Zero-fee period for one biller, in Africa/Cairo time."""

    def __init__(self, biller: str, start: date, end: date) -> None:
        self._biller = biller
        self._start = start
        self._end = end

    def is_active(self, paid_at: datetime) -> bool:
        return self._start <= paid_at.date()
    