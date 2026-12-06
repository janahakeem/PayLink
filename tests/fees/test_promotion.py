from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.fees.domain.promotion import Promotion

CAIRO = ZoneInfo("Africa/Cairo")


def test_promotion_is_active_at_start_of_first_day() -> None:
    promotion = Promotion(
        biller="TopUpNet",
        start=date(2026, 12, 10),
        end=date(2026, 12, 20),
    )

    paid_at = datetime(2026, 12, 10, 0, 0, 0, tzinfo=CAIRO)

    assert promotion.is_active(paid_at) is True

def test_promotion_is_not_active_before_first_day() -> None:
    promotion = Promotion(
        biller="TopUpNet",
        start=date(2026, 12, 10),
        end=date(2026, 12, 20),
    )

    paid_at = datetime(2026, 12, 9, 23, 59, 59, tzinfo=CAIRO)

    assert promotion.is_active(paid_at) is False