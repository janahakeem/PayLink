from decimal import Decimal
from threading import Barrier, Thread
from uuid import uuid4

from sqlalchemy import text

from app.payments.domain.idempotency import PaymentService
from app.payments.domain.ports import BillerOutcome, PaymentInProgress, PaymentRequest
from app.payments.store import SqlIdempotencyStore
from tests.payments.fakes import FakeBiller

from app.common.system_accounts import (
    BILLER_SETTLEMENT_WALLET_ID,
    FEE_INCOME_WALLET_ID,
)
from app.fraud.domain.service import SqlFraudCheckService
from app.payments.domain.lifecycle import PaymentStatus


def test_simultaneous_identical_requests_hold_money_once(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("1000.00"))
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    service = PaymentService(
        store=SqlIdempotencyStore(session_factory), wallet=wallet_service, biller=biller
    )
    request = PaymentRequest(
        wallet_id=wallet_id,
        bill_reference="ELEC-1",
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        idempotency_key=str(uuid4()),
    )
    count = 20
    barrier = Barrier(count)

    def worker():
        barrier.wait()
        try:
            service.submit(request)
        except PaymentInProgress:
            pass

    threads = [Thread(target=worker) for _ in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    with engine.connect() as conn:
        payments = conn.execute(
            text(
                "SELECT count(*) FROM payments WHERE wallet_id = :w AND idempotency_key = :k"
            ),
            {"w": wallet_id, "k": request.idempotency_key},
        ).scalar()
        hold_rows = conn.execute(
            text(
                "SELECT count(*) FROM ledger_entries WHERE wallet_id = :w AND entry_type = 'HOLD'"
            ),
            {"w": wallet_id},
        ).scalar()

    assert payments == 1
    assert hold_rows == 2  # one AVAILABLE debit and one HELD credit
    assert len(biller.calls) == 1
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("647.50"),
        "held": Decimal("352.50"),
    }

def test_two_simultaneous_distinct_payments_only_one_succeeds(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))

    biller = FakeBiller(BillerOutcome.CONFIRMED)

    service = PaymentService(
        store=SqlIdempotencyStore(session_factory),
        wallet=wallet_service,
        biller=biller,
        fraud_checker=SqlFraudCheckService(engine),
    )

    requests = [
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="ELEC-1",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key=str(uuid4()),
        )
        for _ in range(2)
    ]

    barrier = Barrier(2)
    results = []
    errors = []

    def worker(request):
        try:
            barrier.wait()
            results.append(service.submit(request))
        except Exception as exc:
            errors.append(exc)

    threads = [
        Thread(target=worker, args=(request,))
        for request in requests
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert not errors, f"Unexpected errors: {errors}"

    statuses = sorted(
        (result.status for result in results),
        key=lambda status: status.value,
    )

    assert statuses == sorted(
        [PaymentStatus.COMPLETED, PaymentStatus.REJECTED],
        key=lambda status: status.value,
    )

    assert len(biller.calls) == 1

    balance = wallet_service.get_balance(wallet_id)

    assert balance == {
        "available": Decimal("147.50"),
        "held": Decimal("0.00"),
    }
    assert balance["available"] >= Decimal("0.00")

    assert wallet_service.get_balance(
        BILLER_SETTLEMENT_WALLET_ID
    )["available"] == Decimal("350.00")

    assert wallet_service.get_balance(
        FEE_INCOME_WALLET_ID
    )["available"] == Decimal("2.50")

    with engine.connect() as conn:
        payment_counts = conn.execute(
            text(
                "SELECT status, COUNT(*) "
                "FROM payments "
                "WHERE wallet_id = :wallet_id "
                "GROUP BY status"
            ),
            {"wallet_id": wallet_id},
        ).all()

    counts = dict(payment_counts)

    assert counts == {
        "COMPLETED": 1,
        "REJECTED": 1,
    }

def test_many_simultaneous_distinct_payments_never_overdraw(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("350.00"))

    biller = FakeBiller(BillerOutcome.CONFIRMED)

    service = PaymentService(
        store=SqlIdempotencyStore(session_factory),
        wallet=wallet_service,
        biller=biller,
    )

    count = 10
    barrier = Barrier(count)
    results = []
    errors = []

    requests = [
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference=f"ELEC-{i}",
            amount=Decimal("97.50"),
            fee=Decimal("2.50"),
            idempotency_key=str(uuid4()),
        )
        for i in range(count)
    ]

    def worker(request):
        try:
            barrier.wait()
            results.append(service.submit(request))
        except Exception as exc:
            errors.append(exc)

    threads = [
        Thread(target=worker, args=(request,))
        for request in requests
    ]

    for thread in threads:
        thread.start()

    for thread in threads:
        thread.join()

    assert not errors, f"Unexpected errors: {errors}"

    completed = sum(
        result.status is PaymentStatus.COMPLETED
        for result in results
    )
    rejected = sum(
        result.status is PaymentStatus.REJECTED
        for result in results
    )

    assert completed == 3
    assert rejected == 7

    balance = wallet_service.get_balance(wallet_id)

    assert balance == {
        "available": Decimal("50.00"),
        "held": Decimal("0.00"),
    }
    assert balance["available"] >= Decimal("0.00")

    assert wallet_service.get_balance(
        BILLER_SETTLEMENT_WALLET_ID
    )["available"] == Decimal("292.50")

    assert wallet_service.get_balance(
        FEE_INCOME_WALLET_ID
    )["available"] == Decimal("7.50")
