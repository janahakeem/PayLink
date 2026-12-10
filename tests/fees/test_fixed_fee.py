from decimal import Decimal

from app.fees.domain.strategies import FixedFeeStrategy


def test_fixed_fee_returns_configured_amount() -> None:
    strategy = FixedFeeStrategy(fee=Decimal("2.50"))

    assert strategy.calculate(Decimal("350.00")) == Decimal("2.50")
