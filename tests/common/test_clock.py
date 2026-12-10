from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.common.domain.clock import (
    NaiveDatetimeError,
    cairo_date,
    promotion_covers,
    require_aware,
)

CAIRO = ZoneInfo("Africa/Cairo")
UTC = ZoneInfo("UTC")


def test_naive_datetime_is_refused():
    with pytest.raises(NaiveDatetimeError):
        require_aware(datetime(2026, 12, 10, 0, 0))


def test_aware_datetime_is_accepted():
    value = datetime(2026, 12, 10, 0, 0, tzinfo=CAIRO)
    assert require_aware(value) == value


def test_utc_late_evening_is_next_day_in_cairo():
    # 23:30 UTC on 9 Dec is 01:30 on 10 Dec in Cairo (UTC+2 in December)
    paid_at = datetime(2026, 12, 9, 23, 30, tzinfo=UTC)
    assert cairo_date(paid_at).isoformat() == "2026-12-10"


def test_promotion_includes_first_and_last_day_in_cairo():
    start = end = None
    from datetime import date

    start, end = date(2026, 12, 10), date(2026, 12, 20)
    first = datetime(2026, 12, 10, 0, 0, tzinfo=CAIRO)
    last = datetime(2026, 12, 20, 23, 59, 59, tzinfo=CAIRO)
    assert promotion_covers(first, start, end)
    assert promotion_covers(last, start, end)


def test_promotion_excludes_days_just_outside():
    from datetime import date

    start, end = date(2026, 12, 10), date(2026, 12, 20)
    before = datetime(2026, 12, 9, 23, 59, 59, tzinfo=CAIRO)
    after = datetime(2026, 12, 21, 0, 0, 0, tzinfo=CAIRO)
    assert not promotion_covers(before, start, end)
    assert not promotion_covers(after, start, end)
