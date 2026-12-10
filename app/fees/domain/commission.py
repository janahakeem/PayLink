from decimal import Decimal

from app.fees.domain.rounding import round_money


class CommissionCalculator:
    """Agent commission: a fixed share of the service fee."""

    def __init__(self, rate: Decimal) -> None:
        self._rate = rate

    def calculate(self, fee: Decimal) -> Decimal:
        return round_money(fee * self._rate)
