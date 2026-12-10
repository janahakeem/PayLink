from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from app.fees.config import load_fee_config
from app.fees.domain.fee_calculator import FeeCalculator

CAIRO = ZoneInfo("Africa/Cairo")
PAID_AT = datetime(2026, 12, 15, 12, 0, 0, tzinfo=CAIRO)
PROMOTION = {"biller": "TopUpNet", "start": "2026-12-10", "end": "2026-12-20"}


def make_calculator(promotion: dict | None = None) -> FeeCalculator:
    config = load_fee_config()
    if promotion is not None:
        config["promotion"] = promotion
    return FeeCalculator(config)


def test_electricity_fee_for_electroco() -> None:
    fee = make_calculator().calculate_fee("ElectroCo", Decimal("350.00"), PAID_AT)
    assert fee == Decimal("2.50")


def test_water_fee_for_aquaco() -> None:
    fee = make_calculator().calculate_fee("AquaCo", Decimal("350.00"), PAID_AT)
    assert fee == Decimal("2.50")


def test_mobile_topup_fee_for_topupnet() -> None:
    fee = make_calculator().calculate_fee("TopUpNet", Decimal("100.00"), PAID_AT)
    assert fee == Decimal("1.50")


def test_promotion_zeroes_fee_for_chosen_biller_only() -> None:
    calculator = make_calculator(PROMOTION)

    topup_fee = calculator.calculate_fee("TopUpNet", Decimal("100.00"), PAID_AT)
    electricity_fee = calculator.calculate_fee("ElectroCo", Decimal("350.00"), PAID_AT)

    assert topup_fee == Decimal("0.00")
    assert electricity_fee == Decimal("2.50")


def test_promotion_outside_its_dates_does_not_apply() -> None:
    calculator = make_calculator(PROMOTION)
    after_promotion = datetime(2026, 12, 21, 0, 0, 0, tzinfo=CAIRO)

    fee = calculator.calculate_fee("TopUpNet", Decimal("100.00"), after_promotion)

    assert fee == Decimal("1.50")


def test_unknown_biller_is_rejected() -> None:
    with pytest.raises(ValueError):
        make_calculator().calculate_fee("NoSuchBiller", Decimal("10.00"), PAID_AT)


def test_commission_is_forty_percent_of_fee() -> None:
    calculator = make_calculator()

    assert calculator.calculate_commission(Decimal("2.50")) == Decimal("1.00")
    assert calculator.calculate_commission(Decimal("0.00")) == Decimal("0.00")
