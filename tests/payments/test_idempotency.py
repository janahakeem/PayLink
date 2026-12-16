from decimal import Decimal
from threading import Barrier, Thread
from uuid import UUID, uuid4

import pytest

from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    BillerOutcome,
    IdempotencyConflict,
    PaymentInProgress,
    PaymentRequest,
)
from tests.payments.fakes import FakeBiller, FakeIdempotencyStore, FakeWallet

WALLET = UUID("11111111-1111-1111-1111-111111111111")
BILL = Decimal("350.00")
FEE = Decimal("2.50")


def make_request(
    amount=BILL,
    fee=FEE,
    key="key-1",
    bill_reference="ELEC-123",
    service_id: UUID | None = None,
) -> PaymentRequest:
    return PaymentRequest(
        wallet_id=WALLET,
        bill_reference=bill_reference,
        amount=amount,
        fee=fee,
        idempotency_key=key,
        service_id=service_id,
    )


def build(outcome=BillerOutcome.CONFIRMED, available=Decimal("10000.00")):
    wallet = FakeWallet(available)
    biller = FakeBiller(outcome)
    service = PaymentService(store=FakeIdempotencyStore(), wallet=wallet, biller=biller)
    return wallet, biller, service


def test_hard_case_1_same_key_same_details_returns_first_result():
    wallet, biller, service = build()
    first = service.submit(make_request())
    second = service.submit(make_request())
    assert second.payment_id == first.payment_id
    assert second.status is PaymentStatus.COMPLETED
    assert second.replayed is True
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1


def test_same_key_different_amount_is_refused():
    wallet, biller, service = build()
    service.submit(make_request())
    with pytest.raises(IdempotencyConflict):
        service.submit(make_request(amount=Decimal("100.00")))
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1


def test_same_key_different_bill_reference_is_refused():
    wallet, biller, service = build()
    service.submit(make_request())
    with pytest.raises(IdempotencyConflict):
        service.submit(make_request(bill_reference="ELEC-999"))
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1


def test_same_key_different_service_id_is_refused():
    wallet, biller, service = build()
    svc_a, svc_b = uuid4(), uuid4()
    service.submit(make_request(service_id=svc_a))
    with pytest.raises(IdempotencyConflict):
        service.submit(make_request(service_id=svc_b))


def test_repeated_rejected_payment_returns_rejected_without_biller_call():
    wallet, biller, service = build(available=Decimal("10.00"))
    first = service.submit(make_request())
    second = service.submit(make_request())
    assert first.status is PaymentStatus.REJECTED
    assert second.payment_id == first.payment_id
    assert second.status is PaymentStatus.REJECTED
    assert second.replayed is True
    assert biller.calls == []


@pytest.mark.parametrize(
    "outcome, expected",
    [
        (BillerOutcome.CONFIRMED, PaymentStatus.COMPLETED),
        (BillerOutcome.ACCEPTED, PaymentStatus.SENT_TO_BILLER),
        (BillerOutcome.REFUSED, PaymentStatus.REFUNDED),
        (BillerOutcome.TIMEOUT, PaymentStatus.UNKNOWN),
    ],
)
def test_biller_answer_sets_final_status(outcome, expected):
    _, _, service = build(outcome)
    assert service.submit(make_request()).status is expected


def test_confirmed_payment_captures_the_hold():
    wallet, _, service = build(BillerOutcome.CONFIRMED)
    service.submit(make_request())
    assert wallet.held == {}
    assert len(wallet.captured) == 1
    assert wallet.available == Decimal("9647.50")


def test_refused_payment_releases_the_hold_back_to_wallet():
    wallet, _, service = build(BillerOutcome.REFUSED)
    service.submit(make_request())
    assert wallet.available == Decimal("10000.00")
    assert len(wallet.released) == 1
    assert wallet.held == {}


def test_timeout_keeps_the_hold_open():
    wallet, _, service = build(BillerOutcome.TIMEOUT)
    service.submit(make_request())
    assert len(wallet.held) == 1
    assert wallet.available == Decimal("9647.50")


def test_simultaneous_identical_requests_create_one_hold():
    wallet, biller, service = build()
    count = 20
    barrier = Barrier(count)
    completed = []
    in_progress = []

    def worker():
        barrier.wait()
        try:
            completed.append(service.submit(make_request()))
        except PaymentInProgress:
            in_progress.append(1)

    threads = [Thread(target=worker) for _ in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1
    assert len(completed) + len(in_progress) == count


def test_200_identical_requests_produce_one_charge():
    wallet, biller, service = build()
    payment_ids = {service.submit(make_request()).payment_id for _ in range(200)}
    assert len(payment_ids) == 1
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1


def test_float_amount_is_refused():
    with pytest.raises(TypeError):
        make_request(amount=352.5)
