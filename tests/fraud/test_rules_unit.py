from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.fraud.domain.chain import FraudContext, FraudRejection
from app.fraud.domain.rules import (
    AmountRangeRule,
    BlockedAccountRule,
    DailyLimitRule,
    VelocityRule,
)
from app.fraud.domain.service import build_fraud_chain


NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def make_context(**overrides):
    values = {
        "user_id": "user-1",
        "amount": Decimal("100.00"),
        "level": "BASIC",
        "now": NOW,
    }
    values.update(overrides)
    return FraudContext(**values)


def test_blocked_account_rejects_active_manual_block():
    rule = BlockedAccountRule()
    ctx = make_context(
        active_blocks=(
            {"block_type": "MANUAL", "blocked_until": None, "lifted_at": None},
        )
    )
    with pytest.raises(FraudRejection) as exc:
        rule.check(ctx)
    assert exc.value.code == "ACCOUNT_BLOCKED"


def test_blocked_account_rejects_active_velocity_block():
    rule = BlockedAccountRule()
    ctx = make_context(
        active_blocks=(
            {
                "block_type": "VELOCITY",
                "blocked_until": NOW + timedelta(minutes=2),
                "lifted_at": None,
            },
        )
    )
    with pytest.raises(FraudRejection) as exc:
        rule.check(ctx)
    assert exc.value.code == "ACCOUNT_BLOCKED"


def test_expired_velocity_block_does_not_reject():
    rule = BlockedAccountRule()
    ctx = make_context(
        active_blocks=(
            {
                "block_type": "VELOCITY",
                "blocked_until": NOW - timedelta(seconds=1),
                "lifted_at": None,
            },
        )
    )
    rule.check(ctx)


def test_lifted_manual_block_does_not_reject():
    BlockedAccountRule().check(
        make_context(
            active_blocks=(
                {
                    "block_type": "MANUAL",
                    "blocked_until": None,
                    "lifted_at": NOW - timedelta(seconds=1),
                },
            )
        )
    )


@pytest.mark.parametrize(
    ("amount", "accepted"),
    [
        ("4.99", False),
        ("5.00", True),
        ("10000.00", True),
        ("10000.01", False),
    ],
)
def test_amount_range_boundaries(amount, accepted):
    rule = AmountRangeRule(Decimal("5.00"), Decimal("10000.00"))
    if accepted:
        rule.check(make_context(amount=Decimal(amount)))
    else:
        with pytest.raises(FraudRejection) as exc:
            rule.check(make_context(amount=Decimal(amount)))
        assert exc.value.code == "AMOUNT_OUT_OF_RANGE"


def test_daily_limit_exact_equality_passes():
    rule = DailyLimitRule(
        {"BASIC": Decimal("5000.00"), "VERIFIED": Decimal("30000.00")}
    )
    rule.check(
        make_context(
            amount=Decimal("100.00"),
            level="BASIC",
            daily_spent=Decimal("4900.00"),
        )
    )


def test_daily_limit_rejects_only_when_amount_would_exceed_limit():
    rule = DailyLimitRule({"BASIC": Decimal("5000.00")})
    with pytest.raises(FraudRejection) as exc:
        rule.check(
            make_context(
                amount=Decimal("100.01"),
                daily_spent=Decimal("4900.00"),
            )
        )
    assert exc.value.code == "DAILY_LIMIT_EXCEEDED"


def test_daily_limit_uses_verification_level():
    rule = DailyLimitRule(
        {"BASIC": Decimal("5000.00"), "VERIFIED": Decimal("30000.00")}
    )
    rule.check(
        make_context(
            level="VERIFIED",
            amount=Decimal("10000.00"),
            daily_spent=Decimal("20000.00"),
        )
    )


def test_fifth_request_passes():
    VelocityRule().check(make_context(recent_count=4))


def test_sixth_request_rejects_and_requests_velocity_block():
    with pytest.raises(FraudRejection) as exc:
        VelocityRule().check(make_context(recent_count=5))
    assert exc.value.code == "VELOCITY_LIMIT_EXCEEDED"
    assert exc.value.trigger_velocity_block is True


def test_replay_bypasses_velocity_count():
    VelocityRule().check(make_context(recent_count=100, is_replay=True))


def test_chain_order_short_circuits_block_before_amount():
    blocked = BlockedAccountRule()
    amount = blocked.set_next(AmountRangeRule(Decimal("5.00"), Decimal("10000.00")))
    amount.set_next(DailyLimitRule({"BASIC": Decimal("5000.00")}))
    with pytest.raises(FraudRejection) as exc:
        blocked.check(
            make_context(
                amount=Decimal("1.00"),
                active_blocks=(
                    {"block_type": "MANUAL", "blocked_until": None, "lifted_at": None},
                ),
            )
        )
    assert exc.value.code == "ACCOUNT_BLOCKED"



def test_built_chain_uses_approved_four_rule_order():
    chain = build_fraud_chain()
    assert isinstance(chain, BlockedAccountRule)
    assert isinstance(chain._next, AmountRangeRule)
    assert isinstance(chain._next._next, DailyLimitRule)
    assert isinstance(chain._next._next._next, VelocityRule)