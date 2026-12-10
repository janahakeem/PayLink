from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.domain.clock import CAIRO_TZ
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.refund import (
    NotAuthorised,
    PaymentSnapshot,
    RefundNotAllowed,
    RefundService,
    RefundStatus,
)
from tests.payments.fakes import FakeRefundStore, FakeWallet

PAYMENT = uuid4()
WALLET = uuid4()
SUPPORT = uuid4()
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ)


def build(status=PaymentStatus.COMPLETED, wallet=None):
    store = FakeRefundStore(
        {PAYMENT: PaymentSnapshot(PAYMENT, WALLET, status, Decimal("350.00"))}
    )
    wallet = wallet or FakeWallet()
    return RefundService(store, wallet, clock=lambda: NOW), store, wallet


def test_request_on_completed_payment_is_pending_and_moves_no_money():
    service, _, wallet = build()
    refund = service.request(PAYMENT, "wrong meter")
    assert refund.status is RefundStatus.PENDING
    assert wallet.credits == []


@pytest.mark.parametrize("status", [PaymentStatus.FUNDS_HELD, PaymentStatus.REFUNDED])
def test_only_completed_payments_can_be_refunded(status):
    service, *_ = build(status=status)
    with pytest.raises(RefundNotAllowed):
        service.request(PAYMENT, "reason")


def test_second_request_for_same_payment_is_refused():
    service, *_ = build()
    service.request(PAYMENT, "reason")
    with pytest.raises(RefundNotAllowed):
        service.request(PAYMENT, "reason again")


def test_support_approval_credits_bill_amount_without_fee():
    service, store, wallet = build()
    refund = service.request(PAYMENT, "reason")
    decided = service.decide(refund.refund_id, SUPPORT, "SUPPORT", True, "APPROVED_OK")
    assert decided.status is RefundStatus.APPROVED
    assert wallet.credits == [
        (WALLET, Decimal("350.00"), "REFUND", f"REFUND-{PAYMENT}")
    ]
    assert store.get_payment(PAYMENT).status is PaymentStatus.COMPLETED


def test_customer_cannot_approve():
    service, _, wallet = build()
    refund = service.request(PAYMENT, "reason")
    with pytest.raises(NotAuthorised):
        service.decide(refund.refund_id, uuid4(), "CUSTOMER", True, "X")
    assert wallet.credits == []


def test_rejection_moves_no_money():
    service, _, wallet = build()
    refund = service.request(PAYMENT, "reason")
    decided = service.decide(
        refund.refund_id, SUPPORT, "SUPPORT", False, "NOT_ELIGIBLE"
    )
    assert decided.status is RefundStatus.REJECTED
    assert wallet.credits == []


def test_decided_request_cannot_be_decided_again():
    service, *_ = build()
    refund = service.request(PAYMENT, "reason")
    service.decide(refund.refund_id, SUPPORT, "SUPPORT", False, "NOT_ELIGIBLE")
    with pytest.raises(RefundNotAllowed):
        service.decide(refund.refund_id, SUPPORT, "SUPPORT", True, "OK")


class CreditUnavailable(FakeWallet):
    def credit(self, wallet_id, amount, reason, reference):
        raise NotImplementedError("member 1 has not implemented credit()")


def test_failed_credit_leaves_request_pending():
    service, store, _ = build(wallet=CreditUnavailable())
    refund = service.request(PAYMENT, "reason")
    with pytest.raises(NotImplementedError):
        service.decide(refund.refund_id, SUPPORT, "SUPPORT", True, "OK")
    assert store.get(refund.refund_id).status is RefundStatus.PENDING
