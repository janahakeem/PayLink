from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class FraudRejection(Exception):
    """A payment was refused by a fraud rule. `code` is a stable reason code."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass(frozen=True)
class FraudContext:
    user_id: object
    amount: Decimal
    level: str
    now: datetime | None


class FraudRule:
    """One link in the chain (Chain of Responsibility).

    Each rule either refuses the payment (raises FraudRejection) or passes
    it to the next rule. Adding a rule never changes the existing ones.
    """

    def __init__(self) -> None:
        self._next: "FraudRule | None" = None

    def set_next(self, rule: "FraudRule") -> "FraudRule":
        self._next = rule
        return rule

    def check(self, ctx: FraudContext) -> None:
        self._verify(ctx)
        if self._next is not None:
            self._next.check(ctx)

    def _verify(self, ctx: FraudContext) -> None:
        raise NotImplementedError