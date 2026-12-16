from decimal import Decimal

import pytest

from app.payments.domain.limits import SinglePaymentLimitExceeded, check_single_payment


@pytest.mark.parametrize("amount", [Decimal("5.00"), Decimal("350.00"), Decimal("10000.00")])
def test_amounts_inside_the_limit_pass(amount):
    check_single_payment(amount)


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("4.99"), Decimal("10000.01")])
def test_amounts_outside_the_limit_are_refused(amount):
    with pytest.raises(SinglePaymentLimitExceeded):
        check_single_payment(amount)