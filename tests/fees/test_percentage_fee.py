from decimal import Decimal

from app.fees.domain.strategies import PercentageFeeStrategy


def test_percentage_fee_is_rate_times_amount() -> None:
    strategy = PercentageFeeStrategy(
        rate=Decimal("0.015"),
        minimum=Decimal("1.00"),
    )

    assert strategy.calculate(Decimal("100.00")) == Decimal("1.50")


def test_percentage_fee_never_goes_below_minimum() -> None:
    strategy = PercentageFeeStrategy(
        rate=Decimal("0.015"),
        minimum=Decimal("1.00"),
    )

    assert strategy.calculate(Decimal("33.33")) == Decimal("1.00")


def test_percentage_fee_rounds_half_up_to_two_decimals() -> None:
    strategy = PercentageFeeStrategy(
        rate=Decimal("0.015"),
        minimum=Decimal("1.00"),
    )

    assert strategy.calculate(Decimal("103.00")) == Decimal("1.55")
