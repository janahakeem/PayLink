from decimal import Decimal

from app.fraud.chain import FraudContext, FraudRejection, FraudRule


class AmountRangeRule(FraudRule):
    """Single payment must be between min and max (inclusive)."""

    def __init__(self, minimum: Decimal, maximum: Decimal) -> None:
        super().__init__()
        self._min = minimum
        self._max = maximum

    def _verify(self, ctx: FraudContext) -> None:
        if not (self._min <= ctx.amount <= self._max):
            raise FraudRejection(
                "AMOUNT_OUT_OF_RANGE",
                f"amount must be between {self._min} and {self._max}",
            )