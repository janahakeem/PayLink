from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.fees.domain.commission import CommissionCalculator
from app.fees.domain.factory import build_strategy
from app.fees.domain.promotion import Promotion

ZERO_FEE = Decimal("0.00")


class FeeCalculator:
    """Single entry point of the Fees and Commissions module."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._biller_rules: dict[str, str] = config["billers"]
        self._rules_by_code: dict[str, str] = {
            name.strip().upper(): rule for name, rule in self._biller_rules.items()
        }
        self._strategies = {
            rule: build_strategy(config[rule])
            for rule in set(self._biller_rules.values())
        }
        self._promotion = self._build_promotion(config["promotion"])
        self._commission = CommissionCalculator(
            rate=Decimal(config["agent_commission_rate"])
        )

    @staticmethod
    def _build_promotion(entry: dict[str, Any]) -> Promotion | None:
        if entry["biller"] is None:
            return None
        return Promotion(
            biller=entry["biller"],
            start=date.fromisoformat(entry["start"]),
            end=date.fromisoformat(entry["end"]),
        )

    def calculate_fee(self, biller: str, amount: Decimal, paid_at: datetime) -> Decimal:
        code = biller.strip().upper()
        rule = self._rules_by_code.get(code)
        if rule is None:
            raise ValueError(f"Unknown biller: {biller}")

        if self._promotion is not None and self._promotion.applies_to(code, paid_at):
            return ZERO_FEE

        return self._strategies[rule].calculate(amount)

    def calculate_commission(self, fee: Decimal) -> Decimal:
        return self._commission.calculate(fee)
