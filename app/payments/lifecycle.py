from enum import Enum


class PaymentStatus(str, Enum):
    INITIATED = "INITIATED"
    REJECTED = "REJECTED"
    FUNDS_HELD = "FUNDS_HELD"
    SENT_TO_BILLER = "SENT_TO_BILLER"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    REFUNDED = "REFUNDED"


class InvalidTransition(Exception):
    """Raised when a payment tries a move the brief does not allow."""


# Every allowed move from the payment life cycle, and nothing else.
_TRANSITIONS = {
    (PaymentStatus.INITIATED, "funds_ok"): PaymentStatus.FUNDS_HELD,
    (PaymentStatus.INITIATED, "checks_failed"): PaymentStatus.REJECTED,
    (PaymentStatus.FUNDS_HELD, "sent_to_biller"): PaymentStatus.SENT_TO_BILLER,
    (PaymentStatus.SENT_TO_BILLER, "biller_confirmed"): PaymentStatus.COMPLETED,
    (PaymentStatus.SENT_TO_BILLER, "biller_refused"): PaymentStatus.FAILED,
    (PaymentStatus.SENT_TO_BILLER, "timeout"): PaymentStatus.UNKNOWN,
    (PaymentStatus.UNKNOWN, "biller_confirmed"): PaymentStatus.COMPLETED,
    (PaymentStatus.UNKNOWN, "biller_refused"): PaymentStatus.FAILED,
    (PaymentStatus.FAILED, "hold_released"): PaymentStatus.REFUNDED,
}


def transition(current: PaymentStatus, event: str) -> PaymentStatus:
    """Return the next status for a payment, or raise InvalidTransition.

    Only the moves in _TRANSITIONS are allowed. Anything else, including
    any move out of a final state (COMPLETED, REJECTED, REFUNDED), is refused.
    """
    try:
        return _TRANSITIONS[(current, event)]
    except KeyError:
        raise InvalidTransition(
            f"{current.value} cannot take event '{event}'"
        ) from None