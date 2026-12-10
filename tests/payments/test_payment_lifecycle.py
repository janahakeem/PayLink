import pytest

from app.payments.domain.lifecycle import (
    InvalidTransition,
    PaymentStatus,
    transition,
)


# Allowed transitions (brief section 2.5)
@pytest.mark.parametrize(
    "start, event, expected",
    [
        (PaymentStatus.INITIATED, "funds_ok", PaymentStatus.FUNDS_HELD),
        (PaymentStatus.INITIATED, "checks_failed", PaymentStatus.REJECTED),
        (PaymentStatus.FUNDS_HELD, "sent_to_biller", PaymentStatus.SENT_TO_BILLER),
        (PaymentStatus.SENT_TO_BILLER, "biller_confirmed", PaymentStatus.COMPLETED),
        (PaymentStatus.SENT_TO_BILLER, "biller_refused", PaymentStatus.FAILED),
        (PaymentStatus.SENT_TO_BILLER, "timeout", PaymentStatus.UNKNOWN),
        (PaymentStatus.UNKNOWN, "biller_confirmed", PaymentStatus.COMPLETED),
        (PaymentStatus.UNKNOWN, "biller_refused", PaymentStatus.FAILED),
        (PaymentStatus.FAILED, "hold_released", PaymentStatus.REFUNDED),
    ],
)
def test_allowed_transition_moves_to_next_state(start, event, expected):
    assert transition(start, event) == expected


# Final states and forbidden jumps must be refused
@pytest.mark.parametrize(
    "start, event",
    [
        (PaymentStatus.COMPLETED, "biller_refused"),
        (PaymentStatus.REJECTED, "funds_ok"),
        (PaymentStatus.REFUNDED, "hold_released"),
        (PaymentStatus.UNKNOWN, "hold_released"),
        (PaymentStatus.INITIATED, "biller_confirmed"),
    ],
)
def test_forbidden_transition_is_refused(start, event):
    with pytest.raises(InvalidTransition):
        transition(start, event)


def test_unknown_is_never_refunded_directly():
    with pytest.raises(InvalidTransition):
        transition(PaymentStatus.UNKNOWN, "refund")
