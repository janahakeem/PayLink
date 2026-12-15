from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class FraudRejection(Exception):
    """A payment was refused by a fraud rule.

    ``trigger_velocity_block`` tells the SQL service whether this rejection
    must also create a temporary account block.
    """

    def __init__(
        self,
        code: str,
        message: str = "",
        *,
        trigger_velocity_block: bool = False,
    ) -> None:
        super().__init__(message or code)
        self.code = code
        self.trigger_velocity_block = trigger_velocity_block


@dataclass(frozen=True)
class FraudContext:
    """Immutable facts needed by the fraud rules.

    The first four fields intentionally retain their original order and
    required/optional behavior so existing callers remain compatible.
    """

    user_id: object
    amount: Decimal
    level: str
    now: datetime | None
    active_blocks: tuple[object, ...] = ()
    daily_spent: Decimal = Decimal("0.00")
    recent_count: int = 0
    is_replay: bool = False


class FraudRule:
    """One link in a short-circuiting Chain of Responsibility."""

    def __init__(self) -> None:
        self._next: FraudRule | None = None

    def set_next(self, rule: "FraudRule") -> "FraudRule":
        self._next = rule
        return rule

    def check(self, ctx: FraudContext) -> None:
        self._verify(ctx)
        if self._next is not None:
            self._next.check(ctx)

    def _verify(self, ctx: FraudContext) -> None:
        raise NotImplementedError