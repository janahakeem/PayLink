"""Transition entry point. Delegates the rules to the State classes in states.py."""

from app.payments.domain.states import InvalidTransition, PaymentStatus, state_for

__all__ = ["InvalidTransition", "PaymentStatus", "transition"]

_EVENT_METHOD = {
    "funds_ok": "on_funds_ok",
    "checks_failed": "on_checks_failed",
    "sent_to_biller": "on_sent_to_biller",
    "biller_confirmed": "on_biller_confirmed",
    "biller_refused": "on_biller_refused",
    "timeout": "on_timeout",
    "hold_released": "on_hold_released",
}


def transition(current: PaymentStatus, event: str) -> PaymentStatus:
    """Return the next status, or raise InvalidTransition."""
    method = _EVENT_METHOD.get(event)
    if method is None:
        raise InvalidTransition(f"unknown event '{event}'")
    return getattr(state_for(current), method)().status
