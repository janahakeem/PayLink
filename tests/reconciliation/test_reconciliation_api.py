from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet.models import AuditLog, User, Wallet
from app.billers.models import Biller, BillerService
from app.common.domain.clock import CAIRO_TZ
from app.common.deps import get_event_publisher, get_session_factory, get_wallet_port
from app.fees.models import FeePromotion, FeeRule
from app.fees.store import SqlFeeConfigStore
from app.main import app
from app.messaging.domain.events import RECONCILIATION_REQUESTED_EVENT, InMemoryEventBus
from app.payments.models import Payment
from app.reconciliation.models import (
    ReconciliationDifferenceModel,
    ReconciliationReportModel,
    ReconciliationResolutionModel,
)
from tests.payments.fakes import FakeWallet


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture
def api_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
        User.__table__,
        Wallet.__table__,
        Biller.__table__,
        BillerService.__table__,
        AuditLog.__table__,
        Payment.__table__,
        FeeRule.__table__,
        FeePromotion.__table__,
        ReconciliationReportModel.__table__,
        ReconciliationDifferenceModel.__table__,
        ReconciliationResolutionModel.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    SqlFeeConfigStore(factory).upsert_rule(
        "ElectroCo", "electricity", "fixed", Decimal("2.50")
    )
    bus = InMemoryEventBus(auto_dispatch=False)
    wallet = FakeWallet(Decimal("1000.00"))

    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_event_publisher] = lambda: bus
    app.dependency_overrides[get_wallet_port] = lambda: wallet
    client = TestClient(app)
    yield client, factory, bus, wallet
    app.dependency_overrides.clear()
    engine.dispose()


def test_async_reconciliation_queues_event(api_client):
    client, _, bus, _ = api_client
    csv_text = "PL-1,350.00,2026-12-10\nTOTAL,1,350.00\n"

    resp = client.post(
        "/api/v1/reconciliation/run",
        json={
            "biller_code": "ElectroCo",
            "file_date": "2026-12-10",
            "csv_text": csv_text,
        },
    )

    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"
    assert len(bus.pending) == 1
    assert bus.pending[0].event_type == RECONCILIATION_REQUESTED_EVENT


def test_sync_reconciliation_resolves_unknown_and_lists_report(api_client):
    client, factory, _, wallet = api_client
    wallet_id = uuid4()
    payment_id = uuid4()
    payment_ref = f"PAY-{payment_id}"
    wallet.hold(wallet_id, Decimal("352.50"), payment_ref)

    biller_id = uuid4()
    service_id = uuid4()
    with factory() as session:
        session.add(
            Biller(
                biller_id=biller_id,
                code="ELECTROCO",
                name="ElectroCo",
                protocol="REST_JSON",
                adapter_key="electroco",
                is_active=True,
            )
        )
        session.add(
            BillerService(
                service_id=service_id,
                biller_id=biller_id,
                code="ELECTRICITY",
                name="Electricity",
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                is_active=True,
            )
        )
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=wallet_id,
                service_id=service_id,
                idempotency_key=str(uuid4()),
                bill_reference="METER-1",
                amount=Decimal("350.00"),
                service_fee=Decimal("2.50"),
                total_amount=Decimal("352.50"),
                status="UNKNOWN",
                unknown_since=datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ),
                created_at=datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ),
                updated_at=datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ),
            )
        )
        session.commit()

    csv_text = f"{payment_ref},350.00,2026-12-10\nTOTAL,1,350.00\n"
    run_resp = client.post(
        "/api/v1/reconciliation/run",
        params={"async_mode": "false"},
        json={
            "biller_code": "ElectroCo",
            "file_date": "2026-12-10",
            "csv_text": csv_text,
        },
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["file_status"] == "VALID"
    assert run_resp.json()["resolutions"][0]["target_status"] == "COMPLETED"

    list_resp = client.get(
        "/api/v1/reconciliation/reports", params={"biller_code": "ElectroCo"}
    )
    assert list_resp.status_code == 200
    reports = list_resp.json()
    assert len(reports) == 1

    detail_resp = client.get(f"/api/v1/reconciliation/reports/{reports[0]['report_id']}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["resolutions"][0]["reference"] == payment_ref

    missing_resp = client.get(f"/api/v1/reconciliation/reports/{uuid4()}")
    assert missing_resp.status_code == 404


def test_openapi_exposes_all_person4_endpoints(api_client):
    client, _, _, _ = api_client
    schema = client.get("/openapi.json").json()
    paths = set(schema["paths"].keys())
    expected = {
        "/health",
        "/api/v1/fees/quote",
        "/api/v1/fees/rules",
        "/api/v1/fees/rules/{biller_code}",
        "/api/v1/fees/promotion",
        "/api/v1/notifications/payments/{payment_id}",
        "/api/v1/notifications/users/{user_id}",
        "/api/v1/notifications/dispatch",
        "/api/v1/reconciliation/run",
        "/api/v1/reconciliation/reports",
        "/api/v1/reconciliation/reports/{report_id}",
    }
    assert expected.issubset(paths)
