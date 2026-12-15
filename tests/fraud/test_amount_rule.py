from decimal import Decimal

import pytest

from app.fraud.domain.chain import FraudContext, FraudRejection
from app.fraud.domain.rules import AmountRangeRule


def ctx(amount):
    return FraudContext(user_id="u1", amount=Decimal(amount), level="BASIC", now=None)


def test_amount_inside_range_passes():
    AmountRangeRule(Decimal("5.00"), Decimal("10000.00")).check(ctx("100.00"))


@pytest.mark.parametrize("amount", ["4.99", "10000.01"])
def test_amount_outside_range_is_rejected(amount):
    with pytest.raises(FraudRejection) as exc:
        AmountRangeRule(Decimal("5.00"), Decimal("10000.00")).check(ctx(amount))
    assert exc.value.code == "AMOUNT_OUT_OF_RANGE"


@pytest.mark.parametrize("amount", ["5.00", "10000.00"])
def test_boundaries_pass(amount):
    AmountRangeRule(Decimal("5.00"), Decimal("10000.00")).check(ctx(amount))