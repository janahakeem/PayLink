"""PostgreSQL adapter for the fraud-check domain chain."""

import json
import uuid
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.common.domain.clock import CAIRO_TZ, cairo_date, require_aware
from app.fraud.domain.chain import FraudContext, FraudRejection
from app.fraud.domain.rules import (
    AmountRangeRule,
    BlockedAccountRule,
    DailyLimitRule,
    VelocityRule,
)

MONEY_ZERO = Decimal("0.00")


def load_limits_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load and validate the shared Accounts/Wallet limits JSON file."""
    config_path = (
        Path(path)
        if path is not None
        else Path(__file__).resolve().parents[2]
        / "accounts_wallet"
        / "config"
        / "limits.json"
    )
    with config_path.open(encoding="utf-8") as config_file:
        config = json.load(config_file)

    try:
        daily = {
            level: Decimal(str(value))
            for level, value in config["daily_limit"].items()
        }
        minimum = Decimal(str(config["single_payment"]["min"]))
        maximum = Decimal(str(config["single_payment"]["max"]))
    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError("invalid fraud limits configuration") from exc

    if not daily or minimum <= 0 or maximum < minimum:
        raise ValueError("fraud limits must contain positive, ordered amounts")
    if any(limit <= 0 for limit in daily.values()):
        raise ValueError("daily limits must be positive")
    return {
        "daily_limit": daily,
        "single_payment": {"min": minimum, "max": maximum},
    }


def build_fraud_chain(limits: dict[str, Any] | None = None):
    """Build the approved order: block -> amount -> daily -> velocity."""
    resolved = limits if limits is not None else load_limits_config()
    daily_limits = {
        key: Decimal(str(value))
        for key, value in resolved["daily_limit"].items()
    }
    single = resolved["single_payment"]
    minimum = Decimal(str(single["min"]))
    maximum = Decimal(str(single["max"]))

    blocked = BlockedAccountRule()
    amount = AmountRangeRule(minimum, maximum)
    daily = DailyLimitRule(daily_limits)
    velocity = VelocityRule()
    blocked.set_next(amount).set_next(daily).set_next(velocity)
    return blocked


class SqlFraudCheckService:
    """Runs fraud checks and persists velocity blocks using PostgreSQL."""

    def __init__(
        self,
        engine: Engine,
        limits_path: str | Path | None = None,
    ) -> None:
        self._engine = engine
        self._limits = load_limits_config(limits_path)
        self._chain = build_fraud_chain(self._limits)

    def check(
        self,
        wallet_id: uuid.UUID,
        amount: Decimal,
        occurred_at: datetime | None = None,
        *,
        agent_id: uuid.UUID | None = None,
        payment_id: uuid.UUID | None = None,
        is_replay: bool = False,
    ) -> None:
        """Validate a payment; raise FraudRejection when a rule refuses it.

        ``amount`` is the bill amount, never the service fee or total.
        A velocity rejection is committed (including its audit row) before
        the rejection is re-raised to the caller.
        """
        now = occurred_at or datetime.now(CAIRO_TZ)
        require_aware(now)
        now = now.astimezone(CAIRO_TZ)

        rejection: FraudRejection | None = None
        with self._engine.begin() as conn:
            wallet_owner = conn.execute(
                text("SELECT user_id FROM wallets WHERE wallet_id = :wallet_id"),
                {"wallet_id": wallet_id},
            ).scalar_one_or_none()
            if wallet_owner is None:
                raise FraudRejection("WALLET_NOT_FOUND", "wallet does not exist")

            paying_user_id = agent_id or wallet_owner
            user = conn.execute(
                text(
                    "SELECT user_id, verification_level, account_status "
                    "FROM users WHERE user_id = :user_id FOR UPDATE"
                ),
                {"user_id": paying_user_id},
            ).mappings().one_or_none()
            if user is None:
                raise FraudRejection("ACCOUNT_NOT_FOUND", "paying account does not exist")

            active_blocks = conn.execute(
                text(
                    "SELECT block_type, blocked_until, lifted_at "
                    "FROM account_blocks "
                    "WHERE user_id = :user_id AND lifted_at IS NULL "
                    "AND (block_type = 'MANUAL' OR "
                    "(block_type = 'VELOCITY' AND blocked_until > :now))"
                ),
                {"user_id": paying_user_id, "now": now},
            ).mappings().all()

            # An expired velocity block is not active. Restore the account
            # only when no active block of either kind remains.
            if user["account_status"] == "BLOCKED" and not active_blocks:
                conn.execute(
                    text(
                        "UPDATE users SET account_status = 'ACTIVE' "
                        "WHERE user_id = :user_id"
                    ),
                    {"user_id": paying_user_id},
                )

            local_day = cairo_date(now)
            day_start = datetime.combine(local_day, time.min, tzinfo=CAIRO_TZ)
            next_day = day_start + timedelta(days=1)

            user_filter = """
                ((:is_agent AND p.agent_id = :paying_user_id)
                 OR (NOT :is_agent AND p.agent_id IS NULL
                     AND w.user_id = :paying_user_id))
            """
            daily_params: dict[str, Any] = {
                "paying_user_id": paying_user_id,
                "is_agent": agent_id is not None,
                "day_start": day_start,
                "next_day": next_day,
                "payment_id": payment_id,
            }
            daily_spent = conn.execute(
                text(
                    "SELECT COALESCE(SUM(p.amount), 0) "
                    "FROM payments AS p "
                    "JOIN wallets AS w ON w.wallet_id = p.wallet_id "
                    f"WHERE {user_filter} "
                    "AND p.created_at >= :day_start AND p.created_at < :next_day "
                    "AND p.status IN ('COMPLETED','FUNDS_HELD','SENT_TO_BILLER','UNKNOWN') "
                    "AND (:payment_id IS NULL OR p.payment_id <> :payment_id)"
                ),
                daily_params,
            ).scalar_one()
            daily_spent = Decimal(str(daily_spent or MONEY_ZERO))

            recent_count = 0
            if not is_replay:
                recent_count = conn.execute(
                    text(
                        "SELECT COUNT(*) "
                        "FROM payments AS p "
                        "JOIN wallets AS w ON w.wallet_id = p.wallet_id "
                        f"WHERE {user_filter} "
                        "AND p.created_at >= :window_start "
                        "AND p.created_at <= :now "
                        "AND (:payment_id IS NULL OR p.payment_id <> :payment_id)"
                    ),
                    {
                        "paying_user_id": paying_user_id,
                        "is_agent": agent_id is not None,
                        "window_start": now - timedelta(seconds=60),
                        "now": now,
                        "payment_id": payment_id,
                    },
                ).scalar_one()

            context = FraudContext(
                user_id=paying_user_id,
                amount=Decimal(str(amount)),
                level=user["verification_level"],
                now=now,
                active_blocks=tuple(dict(block) for block in active_blocks),
                daily_spent=daily_spent,
                recent_count=int(recent_count),
                is_replay=is_replay,
            )

            try:
                self._chain.check(context)
            except FraudRejection as exc:
                rejection = exc
                if exc.trigger_velocity_block:
                    blocked_until = now + timedelta(minutes=10)
                    conn.execute(
                        text(
                            "INSERT INTO account_blocks "
                            "(block_id, user_id, reason, blocked_until, created_by, "
                            "created_at, lifted_at, block_type) "
                            "VALUES (:block_id, :user_id, :reason, :blocked_until, "
                            "NULL, :created_at, NULL, 'VELOCITY')"
                        ),
                        {
                            "block_id": uuid.uuid4(),
                            "user_id": paying_user_id,
                            "reason": "VELOCITY_LIMIT_EXCEEDED",
                            "blocked_until": blocked_until,
                            "created_at": now,
                        },
                    )
                    conn.execute(
                        text(
                            "UPDATE users SET account_status = 'BLOCKED' "
                            "WHERE user_id = :user_id"
                        ),
                        {"user_id": paying_user_id},
                    )
                    conn.execute(
                        text(
                            "INSERT INTO audit_logs "
                            "(audit_id, actor_id, actor_type, action, entity_type, "
                            "entity_id, reason, before_state, after_state, created_at) "
                            "VALUES (:audit_id, NULL, 'SYSTEM:FraudChecker', "
                            "'VELOCITY_BLOCK', 'USER', :user_id, "
                            "'VELOCITY_LIMIT_EXCEEDED', NULL, NULL, :created_at)"
                        ),
                        {
                            "audit_id": uuid.uuid4(),
                            "user_id": paying_user_id,
                            "created_at": now,
                        },
                    )

        # Raising inside engine.begin() would roll back the block and audit.
        if rejection is not None:
            raise rejection