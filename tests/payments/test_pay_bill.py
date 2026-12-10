from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.domain.clock import CAIRO_TZ, NaiveDatetimeError
from app.fees.config import load_fee_config
from app.fees.domain.fee_calculator import FeeCalculator
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from app.payments.domain.ports import BillerOutcome, FinalOutcome
from tests.payments.fakes import (
    FakeBiller,
    FakeFeeQuoter,
    FakeIdempotencyStore,
    FakeNotifier,
    FakeWallet,
)

CUSTOMER = uuid4()
WALLET = uuid4()
PAID_AT = datetime(2026, 12, 10, 10, 0, tzinfo=CAIRO_TZ)


def build(
    outcome=BillerOutcome.CONFIRMED,
    available=Decimal("10000.00"),
    fee=Decimal("2.50"),
    fees=None,
):
    wallet = FakeWallet(available)
    biller = FakeBiller(outcome)
    notifier = FakeNotifier()
    quoter = fees or FakeFeeQuoter(fee)
    payments = PaymentService(
        store=FakeIdempotencyStore(),
        wallet=wallet,
        biller=biller,
        clock=lambda: PAID_AT,
    )
    return PayBillService(payments, quoter, notifier), wallet, biller, quoter, notifier


def command(key="k-1", amount=Decimal("350.00"), paid_at=PAID_AT):
    return PayBillCommand(
        CUSTOMER, WALLET, "ElectroCo", "METER-1", amount, key, paid_at
    )


def test_fee_comes_from_fee_calculator_and_total_is_held():
    svc, wallet, _, quoter, _ = build()
    svc.pay(command())
    assert quoter.calls == [("ElectroCo", Decimal("350.00"), PAID_AT)]
    assert wallet.hold_calls[0][1] == Decimal("352.50")


def test_real_fee_config_charges_2_50_for_electricity():
    svc, wallet, *_ = build(fees=FeeCalculator(load_fee_config()))
    svc.pay(command())
    assert wallet.hold_calls[0][1] == Decimal("352.50")


def test_zero_promotion_fee_holds_only_the_bill():
    svc, wallet, *_ = build(fee=Decimal("0.00"))
    svc.pay(command())
    assert wallet.hold_calls[0][1] == Decimal("350.00")


def test_completed_payment_notifies_customer_once():
    svc, _, _, _, notifier = build()
    svc.pay(command())
    assert len(notifier.sent) == 1
    assert notifier.sent[0][2] is FinalOutcome.COMPLETED


def test_refused_payment_releases_hold_and_notifies_failure():
    svc, wallet, _, _, notifier = build(BillerOutcome.REFUSED)
    result = svc.pay(command())
    assert result.status is PaymentStatus.REFUNDED
    assert wallet.available == Decimal("10000.00")
    assert len(notifier.sent) == 1
    assert notifier.sent[0][2] is FinalOutcome.FAILED
    assert "biller" in notifier.sent[0][4]


def test_repeat_request_never_notifies_or_charges_again():
    svc, wallet, biller, _, notifier = build()
    svc.pay(command())
    replay = svc.pay(command())
    assert replay.replayed is True
    assert len(notifier.sent) == 1
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1


def test_insufficient_funds_is_rejected_and_not_announced():
    svc, _, biller, _, notifier = build(available=Decimal("10.00"))
    result = svc.pay(command())
    assert result.status is PaymentStatus.REJECTED
    assert biller.calls == []
    assert notifier.sent == []


def test_naive_paid_at_is_refused():
    svc, *_ = build()
    with pytest.raises(NaiveDatetimeError):
        svc.pay(command(paid_at=datetime(2026, 12, 10, 10, 0)))
