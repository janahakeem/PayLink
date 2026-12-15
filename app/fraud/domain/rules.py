from decimal import Decimal
from typing import Any

from app.common.domain.clock import require_aware
from app.fraud.domain.chain import FraudContext, FraudRejection, FraudRule


class BlockedAccountRule(FraudRule):
    """Reject a paying user with an active manual or velocity block."""

    @staticmethod
    def _field(block: object, name: str) -> Any:
        if isinstance(block, dict):
            return block.get(name)
        return getattr(block, name, None)

    def _verify(self, ctx: FraudContext) -> None:
        for block in ctx.active_blocks:
            block_type = self._field(block, "block_type")
            lifted_at = self._field(block, "lifted_at")
            blocked_until = self._field(block, "blocked_until")

            if lifted_at is not None:
                continue
            if block_type == "MANUAL":
                raise FraudRejection("ACCOUNT_BLOCKED", "account has an active manual block")
            if block_type == "VELOCITY":
                if ctx.now is None:
                    # The SQL service supplies only active blocks. A pure
                    # caller without a clock cannot prove that it expired.
                    is_active = blocked_until is not None
                else:
                    require_aware(ctx.now)
                    is_active = blocked_until is not None and blocked_until > ctx.now
                if is_active:
                    raise FraudRejection(
                        "ACCOUNT_BLOCKED", "account has an active velocity block"
                    )


class AmountRangeRule(FraudRule):
    """Single bill amount must be between min and max (inclusive)."""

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


class DailyLimitRule(FraudRule):
    """Enforce the configured daily limit against bill amount only."""

    def __init__(self, limits: dict[str, Decimal]) -> None:
        super().__init__()
        self._limits = limits

    def _verify(self, ctx: FraudContext) -> None:
        limit = self._limits.get(ctx.level)
        if limit is None:
            raise FraudRejection("UNKNOWN_VERIFICATION_LEVEL", ctx.level)
        if ctx.daily_spent + ctx.amount > limit:
            raise FraudRejection(
                "DAILY_LIMIT_EXCEEDED",
                f"daily bill amount would exceed the {ctx.level} limit of {limit}",
            )


class VelocityRule(FraudRule):
    """Allow five requests in 60 seconds; reject the sixth and later."""

    MAX_REQUESTS = 5

    def _verify(self, ctx: FraudContext) -> None:
        if ctx.is_replay:
            return
        if ctx.recent_count >= self.MAX_REQUESTS:
            raise FraudRejection(
                "VELOCITY_LIMIT_EXCEEDED",
                "more than five payment requests were made within 60 seconds",
                trigger_velocity_block=True,
            )