"""Single-payment limit. Pure rule, no database.

Checked on the bill amount, not the fee. 
"""

from decimal import Decimal

SINGLE_PAYMENT_MIN = Decimal("5.00")
SINGLE_PAYMENT_MAX = Decimal("10000.00")


class SinglePaymentLimitExceeded(ValueError):
    """The bill amount is outside the single-payment limit."""


def check_single_payment(
    amount: Decimal,
    minimum: Decimal = SINGLE_PAYMENT_MIN,
    maximum: Decimal = SINGLE_PAYMENT_MAX,
) -> None:
    if amount < minimum:
        raise SinglePaymentLimitExceeded(f"amount {amount} is below the minimum {minimum} EGP")
    if amount > maximum:
        raise SinglePaymentLimitExceeded(f"amount {amount} is above the maximum {maximum} EGP")