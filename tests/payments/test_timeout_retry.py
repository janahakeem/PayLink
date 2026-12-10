from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from app.common.domain.clock import CAIRO_TZ
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerOutcome, PaymentRequest
from app.payments.domain.recovery import RecoveryService
from app.payments.domain.retry_policy import is_timed_out, next_retry_due
from tests.payments.fakes import FakeBiller, FakeIdempotencyStore, FakeWallet

T0 = datetime(2026, 12, 10, 10, 0, 0, tzinfo=CAIRO_TZ)
WALLET = UUID("11111111-1111-1111-1111-111111111111")


def make_request() -> PaymentRequest:
    return PaymentRequest(
        wallet_id=WALLET,
        bill_reference="ELEC-123",
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        idempotency_key="key-1",
    )


def build(biller: FakeBiller):
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    service = PaymentService(
        store=store, wallet=wallet, biller=biller, clock=lambda: T0
    )
    recovery = RecoveryService(store=store, wallet=wallet, biller=biller)
    return wallet, store, service, recovery


# Pure rules


def test_no_answer_after_12_seconds_is_timeout():
    assert is_timed_out(T0, T0 + timedelta(seconds=12)) is True


def test_answer_after_9_seconds_is_not_timeout():
    assert is_timed_out(T0, T0 + timedelta(seconds=9)) is False


def test_never_answered_is_timeout():
    assert is_timed_out(T0, None) is True


def test_naive_time_is_refused():
    with pytest.raises(ValueError):
        is_timed_out(datetime(2026, 12, 10, 10, 0, 0), None)


def test_retries_are_1_5_and_15_minutes_after_unknown():
    assert next_retry_due(T0, 0) == T0 + timedelta(minutes=1)
    assert next_retry_due(T0, 1) == T0 + timedelta(minutes=5)
    assert next_retry_due(T0, 2) == T0 + timedelta(minutes=15)


def test_no_retry_after_three_attempts():
    assert next_retry_due(T0, 3) is None


# Hard case 2: slow biller


def test_hard_case_2_slow_biller_keeps_money_held_and_never_resends():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    wallet, store, service, _ = build(biller)
    result = service.submit(make_request())
    assert result.status is PaymentStatus.UNKNOWN
    assert len(wallet.held) == 1
    assert wallet.captured == {}
    assert wallet.released == []
    assert len(biller.calls) == 1


def test_no_recheck_before_first_retry_is_due():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    _, store, service, recovery = build(biller)
    result = service.submit(make_request())
    assert recovery.run_due(T0 + timedelta(seconds=30)) == 0
    assert biller.query_calls == []
    assert store.current_status(result.payment_id) is PaymentStatus.UNKNOWN


def test_confirmed_recheck_completes_payment_once():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    wallet, store, service, recovery = build(biller)
    result = service.submit(make_request())
    biller.query_answers = [BillerOutcome.CONFIRMED]
    assert recovery.run_due(T0 + timedelta(minutes=1)) == 1
    assert store.current_status(result.payment_id) is PaymentStatus.COMPLETED
    assert len(wallet.captured) == 1
    assert len(biller.calls) == 1


def test_refused_recheck_releases_hold_and_ends_refunded():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    wallet, store, service, recovery = build(biller)
    result = service.submit(make_request())
    biller.query_answers = [BillerOutcome.REFUSED]
    recovery.run_due(T0 + timedelta(minutes=5))
    assert store.current_status(result.payment_id) is PaymentStatus.REFUNDED
    assert len(wallet.released) == 1
    assert wallet.available == Decimal("10000.00")


def test_three_timeouts_leave_payment_unknown_with_money_held():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    wallet, store, service, recovery = build(biller)
    result = service.submit(make_request())
    biller.query_answers = [BillerOutcome.TIMEOUT] * 3
    recovery.run_due(T0 + timedelta(minutes=1))
    recovery.run_due(T0 + timedelta(minutes=5))
    recovery.run_due(T0 + timedelta(minutes=15))
    assert len(biller.query_calls) == 3
    assert store.current_status(result.payment_id) is PaymentStatus.UNKNOWN
    assert len(wallet.held) == 1
    assert wallet.released == []
    assert wallet.captured == {}


def test_after_three_retries_no_more_rechecks():
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    _, _, service, recovery = build(biller)
    service.submit(make_request())
    biller.query_answers = [BillerOutcome.TIMEOUT] * 3
    recovery.run_due(T0 + timedelta(minutes=1))
    recovery.run_due(T0 + timedelta(minutes=5))
    recovery.run_due(T0 + timedelta(minutes=15))
    assert recovery.run_due(T0 + timedelta(hours=1)) == 0
    assert len(biller.query_calls) == 3
