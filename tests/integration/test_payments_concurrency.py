from decimal import Decimal
from threading import Barrier, Thread
from uuid import uuid4

from sqlalchemy import text

from app.payments.domain.idempotency import PaymentService
from app.payments.domain.ports import BillerOutcome, PaymentInProgress, PaymentRequest
from app.payments.store import SqlIdempotencyStore
from tests.payments.fakes import FakeBiller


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
