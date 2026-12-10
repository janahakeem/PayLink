import pytest

from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.states import (
    CompletedState,
    FailedState,
    FundsHeldState,
    InitiatedState,
    InvalidTransition,
    RefundedState,
    RejectedState,
    SentToBillerState,
    UnknownState,
    state_for,
)


def test_each_status_maps_to_one_state_object():
    for status in PaymentStatus:
        assert state_for(status).status is status


def test_initiated_can_fund_or_reject():
    assert isinstance(InitiatedState().on_funds_ok(), FundsHeldState)
    assert isinstance(InitiatedState().on_checks_failed(), RejectedState)


def test_sent_to_biller_resolves_by_biller_answer():
    assert isinstance(SentToBillerState().on_biller_confirmed(), CompletedState)
    assert isinstance(SentToBillerState().on_biller_refused(), FailedState)
    assert isinstance(SentToBillerState().on_timeout(), UnknownState)


def test_unknown_can_still_be_resolved_later():
    assert isinstance(UnknownState().on_biller_confirmed(), CompletedState)
    assert isinstance(UnknownState().on_biller_refused(), FailedState)


def test_unknown_has_no_direct_refund():
    with pytest.raises(InvalidTransition):
        UnknownState().on_hold_released()


def test_final_states_refuse_every_event():
    for state in (CompletedState(), RejectedState(), RefundedState()):
        with pytest.raises(InvalidTransition):
            state.on_biller_refused()


def test_failed_releases_to_refunded_only():
    assert isinstance(FailedState().on_hold_released(), RefundedState)
    with pytest.raises(InvalidTransition):
        FailedState().on_biller_confirmed()
