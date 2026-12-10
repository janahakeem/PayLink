from decimal import Decimal

from app.fees.domain.strategies import TieredFeeStrategy


def test_tiered_fee_at_threshold_uses_lower_fee() -> None:
    strategy = TieredFeeStrategy(
        threshold=Decimal("200.00"),
        fee_up_to_threshold=Decimal("2.00"),
        fee_above_threshold=Decimal("4.00"),
    )

    assert strategy.calculate(Decimal("200.00")) == Decimal("2.00")


def test_tiered_fee_above_threshold_uses_higher_fee() -> None:
    strategy = TieredFeeStrategy(
        threshold=Decimal("200.00"),
        fee_up_to_threshold=Decimal("2.00"),
        fee_above_threshold=Decimal("4.00"),
    )

    assert strategy.calculate(Decimal("200.01")) == Decimal("4.00")
