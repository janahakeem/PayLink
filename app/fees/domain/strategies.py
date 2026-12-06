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


class TieredFeeStrategy:
    """Fee rule with one fee up to a threshold and another fee above it."""

    def __init__(
        self,
        threshold: Decimal,
        fee_up_to_threshold: Decimal,
        fee_above_threshold: Decimal,
    ) -> None:
        self._threshold = threshold
        self._fee_up_to_threshold = fee_up_to_threshold
        self._fee_above_threshold = fee_above_threshold

    def calculate(self, amount: Decimal) -> Decimal:
        if amount <= self._threshold:
            return self._fee_up_to_threshold
        return self._fee_above_threshold