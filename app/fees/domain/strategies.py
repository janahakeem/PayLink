from decimal import ROUND_HALF_UP, Decimal

class FixedFeeStrategy:
    """Fee rule that always charges the same configured amount."""

    def __init__(self, fee: Decimal) -> None:
        self._fee = fee

    def calculate(self, amount: Decimal) -> Decimal:
        return self._fee


class PercentageFeeStrategy:
    """Fee rule that charges a percentage of the amount."""

    def __init__(self, rate: Decimal, minimum: Decimal) -> None:
        self._rate = rate
        self._minimum = minimum

    def calculate(self, amount: Decimal) -> Decimal:
        fee = (amount * self._rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return max(fee, self._minimum)