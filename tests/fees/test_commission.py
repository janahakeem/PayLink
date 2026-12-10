from decimal import Decimal

from app.fees.domain.commission import CommissionCalculator


def make_calculator() -> CommissionCalculator:
    return CommissionCalculator(rate=Decimal("0.40"))


def test_commission_is_forty_percent_of_fee() -> None:
    assert make_calculator().calculate(Decimal("2.50")) == Decimal("1.00")


def test_commission_is_zero_for_promotional_zero_fee() -> None:
    assert make_calculator().calculate(Decimal("0.00")) == Decimal("0.00")


def test_commission_is_rounded_to_two_decimals() -> None:
    assert make_calculator().calculate(Decimal("1.55")) == Decimal("0.62")
    assert make_calculator().calculate(Decimal("1.01")) == Decimal("0.40")
