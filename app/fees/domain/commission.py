from decimal import ROUND_HALF_UP, Decimal


class CommissionCalculator:
    """Agent commission: a fixed share of the service fee."""

    def __init__(self, rate: Decimal) -> None:
        self._rate = rate

    def calculate(self, fee: Decimal) -> Decimal:
        return (fee * self._rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )