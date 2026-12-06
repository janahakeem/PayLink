from decimal import Decimal


class FixedFeeStrategy:
    """Fee rule that always charges the same configured amount."""

    def __init__(self, fee: Decimal) -> None:
        self._fee = fee

    def calculate(self, amount: Decimal) -> Decimal:
        return self._fee