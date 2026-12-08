import os
import subprocess
from decimal import Decimal
from threading import Barrier, Thread
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.payments.domain.idempotency import PaymentService
from app.payments.domain.ports import PaymentInProgress, PaymentRequest
from app.payments.store import SqlIdempotencyStore
from tests.payments.fakes import FakeBiller, FakeWallet

pytestmark = pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="needs DATABASE_URL pointing at PostgreSQL",
)


@pytest.fixture(scope="module")
def engine():
    subprocess.run(["alembic", "upgrade", "head"], check=True)
    return create_engine(os.environ["DATABASE_URL"])


@pytest.fixture
def wallet_id(engine):
    suffix = uuid4().int % 10**8
    user_id, wallet = uuid4(), uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                "password_hash, role, verification_level, account_status) "
                "VALUES (:u, 'Test', :p, :n, 'x', 'CUSTOMER', 'BASIC', 'ACTIVE')"
            ),
            {"u": user_id, "p": f"010{suffix:08d}", "n": f"{suffix:014d}"},
        )
        conn.execute(
            text(
                "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                "VALUES (:w, :u, 'EGP', 'ACTIVE')"
            ),
            {"w": wallet, "u": user_id},
        )
    return str(wallet)


def test_database_keeps_one_payment_under_simultaneous_requests(engine, wallet_id):
    store = SqlIdempotencyStore(sessionmaker(bind=engine))
    wallet, biller = FakeWallet(), FakeBiller()
    service = PaymentService(store=store, wallet=wallet, biller=biller)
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
        rows = conn.execute(
            text("SELECT count(*) FROM payments WHERE wallet_id = :w AND idempotency_key = :k"),
            {"w": wallet_id, "k": request.idempotency_key},
        ).scalar()
    assert rows == 1
    assert len(wallet.hold_calls) == 1
    assert len(biller.calls) == 1