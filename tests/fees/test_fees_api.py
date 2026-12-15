from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet.models import AuditLog, User
from app.common.deps import get_session_factory
from app.fees.models import FeePromotion, FeeRule
from app.fees.store import SqlFeeConfigStore
from app.main import app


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
        AuditLog.__table__,
        FeeRule.__table__,
        FeePromotion.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    store = SqlFeeConfigStore(factory)
    store.upsert_rule("ElectroCo", "electricity", "fixed", Decimal("2.50"))
    store.upsert_rule(
        "TopUpNet",
        "mobile_topup",
        "percentage",
        Decimal("0.015"),
        minimum_fee=Decimal("1.00"),
    )

    app.dependency_overrides[get_session_factory] = lambda: factory
    client = TestClient(app)
    yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


def test_quote_fee_for_customer_and_agent(api_client):
    client, _ = api_client

    customer_resp = client.post(
        "/api/v1/fees/quote",
        json={
            "biller_code": "ElectroCo",
            "amount": "350.00",
            "paid_at": "2026-12-13T12:00:00+02:00",
            "is_agent": False,
        },
    )
    assert customer_resp.status_code == 200
    assert customer_resp.json() == {
        "biller_code": "ElectroCo",
        "amount": "350.00",
        "fee": "2.50",
        "total": "352.50",
        "agent_commission": "0.00",
    }

    agent_resp = client.post(
        "/api/v1/fees/quote",
        json={
            "biller_code": "ElectroCo",
            "amount": "350.00",
            "paid_at": "2026-12-13T12:00:00+02:00",
            "is_agent": True,
        },
    )
    assert agent_resp.status_code == 200
    assert agent_resp.json()["agent_commission"] == "1.00"


def test_quote_fee_unknown_biller_returns_404(api_client):
    client, _ = api_client
    resp = client.post(
        "/api/v1/fees/quote",
        json={"biller_code": "UnknownCo", "amount": "100.00"},
    )
    assert resp.status_code == 404


def test_admin_can_update_fee_rule_and_audit_is_recorded(api_client):
    client, factory = api_client
    admin_id = str(uuid4())

    forbidden = client.put(
        "/api/v1/fees/rules/ElectroCo",
        headers={"X-Actor-Role": "CUSTOMER"},
        json={
            "rule_name": "electricity",
            "fee_type": "fixed",
            "fee_value": "3.00",
            "reason": "unauthorized",
        },
    )
    assert forbidden.status_code == 403

    updated = client.put(
        "/api/v1/fees/rules/ElectroCo",
        headers={"X-Actor-Role": "ADMIN", "X-Actor-Id": admin_id},
        json={
            "rule_name": "electricity",
            "fee_type": "fixed",
            "fee_value": "3.00",
            "reason": "TARIFF_ADJUSTMENT",
        },
    )
    assert updated.status_code == 200
    assert updated.json() == {"biller_code": "ElectroCo", "status": "updated"}

    rules_resp = client.get("/api/v1/fees/rules")
    assert rules_resp.status_code == 200
    by_biller = {r["biller_code"]: r for r in rules_resp.json()["rules"]}
    assert Decimal(by_biller["ElectroCo"]["fee_value"]) == Decimal("3.00")

    with factory() as session:
        audits = session.execute(select(AuditLog)).scalars().all()
        assert len(audits) == 1
        assert audits[0].action == "FEE_RULE_UPSERT"
        assert audits[0].reason == "TARIFF_ADJUSTMENT"


def test_admin_can_set_and_clear_promotion(api_client):
    client, _ = api_client
    admin_headers = {"X-Actor-Role": "ADMIN", "X-Actor-Id": str(uuid4())}

    set_resp = client.put(
        "/api/v1/fees/promotion",
        headers=admin_headers,
        json={
            "biller_code": "ElectroCo",
            "start_date": "2026-12-10",
            "end_date": "2026-12-20",
            "reason": "WINTER_PROMO",
        },
    )
    assert set_resp.status_code == 200

    quote = client.post(
        "/api/v1/fees/quote",
        json={
            "biller_code": "ElectroCo",
            "amount": "350.00",
            "paid_at": "2026-12-13T12:00:00+02:00",
        },
    )
    assert quote.status_code == 200
    assert quote.json()["fee"] == "0.00"

    clear_resp = client.delete(
        "/api/v1/fees/promotion",
        headers=admin_headers,
        params={"reason": "PROMO_ENDED"},
    )
    assert clear_resp.status_code == 200

    rules_resp = client.get("/api/v1/fees/rules")
    assert rules_resp.json()["active_promotion"] is None


def test_admin_endpoints_reject_missing_actor_id_without_saving_audit(api_client):
    client, factory = api_client

    rule_resp = client.put(
        "/api/v1/fees/rules/ElectroCo",
        headers={"X-Actor-Role": "ADMIN"},
        json={
            "rule_name": "electricity",
            "fee_type": "fixed",
            "fee_value": "9.00",
            "reason": "MISSING_ACTOR",
        },
    )
    assert rule_resp.status_code == 400

    blank_resp = client.put(
        "/api/v1/fees/promotion",
        headers={"X-Actor-Role": "ADMIN", "X-Actor-Id": "   "},
        json={
            "biller_code": "ElectroCo",
            "start_date": "2026-12-10",
            "end_date": "2026-12-20",
            "reason": "MISSING_ACTOR",
        },
    )
    assert blank_resp.status_code == 400

    delete_resp = client.delete(
        "/api/v1/fees/promotion",
        headers={"X-Actor-Role": "ADMIN"},
        params={"reason": "MISSING_ACTOR"},
    )
    assert delete_resp.status_code == 400

    rules_resp = client.get("/api/v1/fees/rules")
    by_biller = {r["biller_code"]: r for r in rules_resp.json()["rules"]}
    assert Decimal(by_biller["ElectroCo"]["fee_value"]) == Decimal("2.50")
    assert rules_resp.json()["active_promotion"] is None

    with factory() as session:
        assert session.execute(select(AuditLog)).scalars().all() == []
