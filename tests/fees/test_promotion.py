from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.fees.domain.promotion import Promotion

CAIRO = ZoneInfo("Africa/Cairo")
UTC = ZoneInfo("UTC")


def make_promotion() -> Promotion:
    return Promotion(
        biller="TopUpNet",
        start=date(2026, 12, 10),
        end=date(2026, 12, 20),
    )


def test_active_at_start_of_first_day() -> None:
    paid_at = datetime(2026, 12, 10, 0, 0, 0, tzinfo=CAIRO)
    assert make_promotion().is_active(paid_at) is True


def test_active_at_end_of_last_day() -> None:
    paid_at = datetime(2026, 12, 20, 23, 59, 59, tzinfo=CAIRO)
    assert make_promotion().is_active(paid_at) is True


def test_not_active_before_first_day() -> None:
    paid_at = datetime(2026, 12, 9, 23, 59, 59, tzinfo=CAIRO)
    assert make_promotion().is_active(paid_at) is False


def test_not_active_after_last_day() -> None:
    paid_at = datetime(2026, 12, 21, 0, 0, 0, tzinfo=CAIRO)
    assert make_promotion().is_active(paid_at) is False


def test_uses_cairo_date_for_utc_timestamp() -> None:
    # 22:30 UTC on 9 December is 00:30 on 10 December in Cairo
    paid_at = datetime(2026, 12, 9, 22, 30, 0, tzinfo=UTC)
    assert make_promotion().is_active(paid_at) is True


def test_applies_to_chosen_biller_only() -> None:
    paid_at = datetime(2026, 12, 15, 12, 0, 0, tzinfo=CAIRO)
    promotion = make_promotion()

    assert promotion.applies_to("TopUpNet", paid_at) is True
    assert promotion.applies_to("ElectroCo", paid_at) is False
