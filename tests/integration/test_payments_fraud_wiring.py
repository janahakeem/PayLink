from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.common.db import reset_engine_cache
from app.common.deps import build_payment_service
from app.main import app
from app.payments.deps import get_biller_port
from app.payments.domain.ports import BillerOutcome
from tests.payments.fakes import FakeBiller


@pytest.fixture(autouse=True)
def _restore_engine_cache():
    yield
    reset_engine_cache()


def test_endpoint_refuses_a_payment_the_wallet_cannot_cover_and_holds_nothing(
    engine, make_wallet, monkeypatch
):
    monkeypatch.setenv("DATABASE_URL", engine.url.render_as_string(hide_password=False))
    reset_engine_cache()
    wallet_id = make_wallet(available=Decimal("100.00"))
    with engine.connect() as conn:
        customer_id = conn.execute(
            text("SELECT user_id FROM wallets WHERE wallet_id = :w"), {"w": wallet_id}
        ).scalar_one()
    app.dependency_overrides[get_biller_port] = lambda: FakeBiller(BillerOutcome.CONFIRMED)
    try:
        response = TestClient(app).post(
            "/api/v1/payments",
            json={
                "wallet_id": str(wallet_id),
                "customer_id": str(customer_id),
                "biller_code": "ELECTROCO",
                "bill_reference": "METER-1",
                "amount": "350.00",
            },
            headers={"Idempotency-Key": f"fw-{uuid4()}"},
        )
    finally:
        app.dependency_overrides.clear()
    assert response.status_code in (200, 201)
    assert response.json()["status"] == "REJECTED"
    with engine.connect() as conn:
        holds = conn.execute(
            text("SELECT count(*) FROM ledger_entries WHERE wallet_id = :w AND entry_type = 'HOLD'"),
            {"w": wallet_id},
        ).scalar()
    assert holds == 0


def test_the_payment_service_built_for_the_endpoint_has_fraud_checks_wired(engine):
    reset_engine_cache()
    service = build_payment_service(FakeBiller(BillerOutcome.CONFIRMED), engine=engine)
    assert service._fraud_checker is not None