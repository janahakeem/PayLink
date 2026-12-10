"""State pattern for the payment life cycle (brief 2.5).

Each status is a class. A class answers only the events it allows, and
raises InvalidTransition for every other event.
"""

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
    """Raised when a state is asked to do something the brief does not allow."""


class PaymentState:
    status: PaymentStatus

    def _refuse(self, event: str):
        raise InvalidTransition(f"{self.status.value} cannot take event '{event}'")

    def on_funds_ok(self):
        self._refuse("funds_ok")

    def on_checks_failed(self):
        self._refuse("checks_failed")

    def on_sent_to_biller(self):
        self._refuse("sent_to_biller")

    def on_biller_confirmed(self):
        self._refuse("biller_confirmed")

    def on_biller_refused(self):
        self._refuse("biller_refused")

    def on_timeout(self):
        self._refuse("timeout")

    def on_hold_released(self):
        self._refuse("hold_released")


class InitiatedState(PaymentState):
    status = PaymentStatus.INITIATED

    def on_funds_ok(self):
        return FundsHeldState()

    def on_checks_failed(self):
        return RejectedState()


class FundsHeldState(PaymentState):
    status = PaymentStatus.FUNDS_HELD

    def on_sent_to_biller(self):
        return SentToBillerState()


class SentToBillerState(PaymentState):
    status = PaymentStatus.SENT_TO_BILLER

    def on_biller_confirmed(self):
        return CompletedState()

    def on_biller_refused(self):
        return FailedState()

    def on_timeout(self):
        return UnknownState()


class UnknownState(PaymentState):
    status = PaymentStatus.UNKNOWN

    def on_biller_confirmed(self):
        return CompletedState()

    def on_biller_refused(self):
        return FailedState()


class FailedState(PaymentState):
    status = PaymentStatus.FAILED

    def on_hold_released(self):
        return RefundedState()


class CompletedState(PaymentState):
    status = PaymentStatus.COMPLETED


class RejectedState(PaymentState):
    status = PaymentStatus.REJECTED


class RefundedState(PaymentState):
    status = PaymentStatus.REFUNDED


_STATES = {
    cls.status: cls
    for cls in (
        InitiatedState,
        FundsHeldState,
        SentToBillerState,
        UnknownState,
        FailedState,
        CompletedState,
        RejectedState,
        RefundedState,
    )
}


def state_for(status: PaymentStatus) -> PaymentState:
    return _STATES[status]()
