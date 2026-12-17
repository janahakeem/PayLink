"""Unit tests for asynchronous biller callbacks (FR-14, US-14, Hard Case #6)."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.common.domain.clock import CAIRO_TZ
from app.fees.config import load_fee_config
from app.fees.domain.fee_calculator import FeeCalculator
from app.fees.domain.payout import CommissionPayoutService
from app.payments.domain.callbacks import (
    BillerCallbackService,
    CallbackInput,
    InvalidCallbackPayload,
    CallbackOutcome,
    CallbackPaymentRecord,
    UnauthenticatedCallback,
)
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import FinalOutcome
from tests.payments.fakes import FakeNotifier, FakeWallet

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=CAIRO_TZ)


class FakeCallbackStore:
    def __init__(self, record: CallbackPaymentRecord) -> None:
        self.biller_id = record.biller_id
        self.record = record
        self.seen_events: set[tuple[UUID, str]] = set()
        self.duplicate_logs: list[str] = []
        self.conflicts: list[str] = []
        self.resolutions: list[PaymentStatus] = []

    def get_biller_id(self, biller_code: str) -> UUID | None:
        return self.biller_id if biller_code.upper() == "TOPUPNET" else None

    def has_event(self, biller_id: UUID, event_id: str) -> bool:
        return (biller_id, event_id) in self.seen_events

    def log_duplicate(self, biller_code, biller_id, event_id, payment_id, payload):
        self.duplicate_logs.append(event_id)

    def get_payment_for_update(self, payment_id: UUID) -> CallbackPaymentRecord | None:
        return self.record if payment_id == self.record.payment_id else None

    def record_conflict(
        self, biller_code, biller_id, event_id, payment_id, payload, incoming_status, current_status
    ):
        self.seen_events.add((biller_id, event_id))
        self.conflicts.append(event_id)

    def apply_resolution(
        self,
        biller_code,
        biller_id,
        event_id,
        payment_id,
        payload,
        from_status,
        transitions,
        final_status,
        audit_reason,
        occurred_at,
    ):
        self.seen_events.add((biller_id, event_id))
        self.record = CallbackPaymentRecord(
            payment_id=self.record.payment_id,
            biller_id=self.record.biller_id,
            wallet_id=self.record.wallet_id,
            customer_id=self.record.customer_id,
            agent_id=self.record.agent_id,
            amount=self.record.amount,
            service_fee=self.record.service_fee,
            status=final_status,
        )
        self.resolutions.append(final_status)


def _setup(status=PaymentStatus.SENT_TO_BILLER, agent_id=None):
    payment_id = uuid4()
    wallet_id = uuid4()
    customer_id = uuid4()
    wallet = FakeWallet(Decimal("1000.00"))
    wallet.hold(wallet_id, Decimal("101.50"), f"PAY-{payment_id}")
    record = CallbackPaymentRecord(
        payment_id=payment_id,
        biller_id=uuid4(),
        wallet_id=wallet_id,
        customer_id=customer_id,
        agent_id=agent_id,
        amount=Decimal("100.00"),
        service_fee=Decimal("1.50"),
        status=status,
    )
    store = FakeCallbackStore(record)
    notifier = FakeNotifier()
    calc = FeeCalculator(load_fee_config())
    payout = CommissionPayoutService(calc, wallet)
    service = BillerCallbackService(
        store=store,
        wallet=wallet,
        notifier=notifier,
        commission_payout=payout,
        clock=lambda: NOW,
    )
    return service, store, wallet, notifier, payment_id


def test_hard_case_6_duplicate_success_callback_completes_once_and_ignores_second():
    agent_id = uuid4()
    service, store, wallet, notifier, payment_id = _setup(agent_id=agent_id)
    cb = CallbackInput(
        biller_code="TOPUPNET",
        event_id="evt-1",
        client_reference=f"PAY-{payment_id}",
        status="success",
        payload={"eventId": "evt-1", "status": "success"},
    )

    first = service.process(cb)
    second = service.process(cb)

    assert first.outcome is CallbackOutcome.PROCESSED
    assert first.payment_status is PaymentStatus.COMPLETED
    assert second.outcome is CallbackOutcome.DUPLICATE_IGNORED
    assert second.payment_status is PaymentStatus.COMPLETED
    assert store.duplicate_logs == ["evt-1"]
    assert len(wallet.captured) == 1
    assert len(wallet.credits) == 1  # agent commission paid once
    assert len(notifier.sent) == 1
    assert notifier.sent[0][2] is FinalOutcome.COMPLETED


def test_failure_callback_releases_hold_and_notifies_customer():
    service, store, wallet, notifier, payment_id = _setup()
    res = service.process(
        CallbackInput(
            biller_code="TOPUPNET",
            event_id="evt-fail-1",
            client_reference=f"PAY-{payment_id}",
            status="failed",
            payload={"eventId": "evt-fail-1", "status": "failed"},
            reason="subscriber inactive",
        )
    )
    assert res.outcome is CallbackOutcome.PROCESSED
    assert res.payment_status is PaymentStatus.REFUNDED
    assert wallet.available == Decimal("1000.00")
    assert wallet.held == {}
    assert len(notifier.sent) == 1
    assert notifier.sent[0][2] is FinalOutcome.FAILED
    assert "subscriber inactive" in notifier.sent[0][4]


def test_conflicting_callback_preserves_first_final_result_and_flags():
    service, store, wallet, notifier, payment_id = _setup(
        status=PaymentStatus.COMPLETED
    )
    res = service.process(
        CallbackInput(
            biller_code="TOPUPNET",
            event_id="evt-conflict-1",
            client_reference=f"PAY-{payment_id}",
            status="failed",
            payload={"eventId": "evt-conflict-1", "status": "failed"},
        )
    )
    assert res.outcome is CallbackOutcome.CONFLICTING
    assert res.payment_status is PaymentStatus.COMPLETED
    assert store.conflicts == ["evt-conflict-1"]
    assert wallet.released == []
    assert notifier.sent == []


def test_unauthenticated_callback_is_rejected_without_side_effects():
    service, store, wallet, notifier, payment_id = _setup()
    with pytest.raises(UnauthenticatedCallback):
        service.process(
            CallbackInput(
                biller_code="TOPUPNET",
                event_id="evt-unauth",
                client_reference=f"PAY-{payment_id}",
                status="success",
                payload={},
                is_authenticated=False,
            )
        )
    assert len(wallet.held) == 1
    assert notifier.sent == []

def test_callback_from_different_biller_cannot_complete_payment():
    from dataclasses import replace

    service, store, wallet, notifier, payment_id = _setup()
    store.record = replace(store.record, biller_id=uuid4())
    with pytest.raises(InvalidCallbackPayload, match="biller"):
        service.process(CallbackInput(
            biller_code="TOPUPNET",
            event_id="wrong-provider",
            client_reference=f"PAY-{payment_id}",
            status="success",
            payload={},
        ))
    assert len(wallet.held) == 1
    assert not wallet.captured
    assert not store.resolutions
    assert not notifier.sent
