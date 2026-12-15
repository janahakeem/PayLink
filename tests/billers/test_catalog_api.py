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
from app.billers.models import Biller, BillerRequiredField, BillerService
from app.common.deps import get_session_factory
from app.main import app


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture
def catalog_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
        User.__table__,
        AuditLog.__table__,
        Biller.__table__,
        BillerService.__table__,
        BillerRequiredField.__table__,
    ):
        table.create(engine)

    factory = sessionmaker(bind=engine)
    with factory() as session:
        electroco = Biller(
            code="ELECTROCO",
            name="ElectroCo",
            protocol="REST_JSON",
            adapter_key="electroco",
            is_active=True,
        )
        aquaco = Biller(
            code="AQUACO",
            name="AquaCo",
            protocol="SOAP_XML",
            adapter_key="aquaco",
            is_active=False,
        )
        session.add_all((electroco, aquaco))
        session.flush()

        electricity = BillerService(
            biller_id=electroco.biller_id,
            code="ELECTRICITY",
            name="Electricity",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            is_active=True,
        )
        water = BillerService(
            biller_id=aquaco.biller_id,
            code="WATER",
            name="Water",
            min_amount=Decimal("5.00"),
            max_amount=Decimal("10000.00"),
            is_active=True,
        )
        session.add_all((electricity, water))
        session.flush()
        session.add(
            BillerRequiredField(
                service_id=electricity.service_id,
                field_name="meter_number",
                field_type="string",
                is_required=True,
            )
        )
        session.commit()

    app.dependency_overrides[get_session_factory] = lambda: factory
    try:
        yield TestClient(app), factory
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_customer_catalog_lists_services_required_fields_and_unavailable_billers(
    catalog_client,
):
    client, _ = catalog_client
    response = client.get("/api/v1/billers")

    assert response.status_code == 200
    billers = {biller["code"]: biller for biller in response.json()}
    assert billers["ELECTROCO"]["status"] == "ACTIVE"
    electricity = billers["ELECTROCO"]["services"][0]
    assert electricity["code"] == "ELECTRICITY"
    assert electricity["required_fields"] == [
        {
            "field_name": "meter_number",
            "field_type": "string",
            "is_required": True,
        }
    ]
    assert billers["AQUACO"]["status"] == "UNAVAILABLE"


def test_admin_can_add_biller_service_fields_and_audit_change(catalog_client):
    client, factory = catalog_client
    admin_id = uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=admin_id,
                full_name="Catalog Admin",
                phone_number="201000000001",
                national_id="ADMIN000001",
                password_hash="test-hash",
                role="ADMIN",
            )
        )
        session.commit()

    payload = {
        "code": "SOLARCO",
        "name": "SolarCo",
        "protocol": "REST_JSON",
        "adapter_key": "solarco",
        "services": [
            {
                "code": "ELECTRICITY",
                "name": "Solar electricity",
                "min_amount": "5.00",
                "max_amount": "10000.00",
                "required_fields": [
                    {
                        "field_name": "meter_number",
                        "field_type": "string",
                        "is_required": True,
                    }
                ],
            }
        ],
        "reason": "NEW_BILLER",
    }

    forbidden = client.post(
        "/api/v1/billers",
        headers={"X-Actor-Role": "CUSTOMER"},
        json=payload,
    )
    assert forbidden.status_code == 403

    response = client.post(
        "/api/v1/billers",
        headers={"X-Actor-Role": "ADMIN", "X-Actor-Id": str(admin_id)},
        json=payload,
    )

    assert response.status_code == 201
    with factory() as session:
        biller = session.execute(
            select(Biller).where(Biller.code == "SOLARCO")
        ).scalar_one()
        service = session.execute(
            select(BillerService).where(BillerService.biller_id == biller.biller_id)
        ).scalar_one()
        required_field = session.execute(
            select(BillerRequiredField).where(
                BillerRequiredField.service_id == service.service_id
            )
        ).scalar_one()
        audit = session.execute(
            select(AuditLog).where(AuditLog.entity_id == biller.biller_id)
        ).scalar_one()

    assert service.min_amount == Decimal("5.00")
    assert service.max_amount == Decimal("10000.00")
    assert required_field.field_name == "meter_number"
    assert audit.actor_id == admin_id
    assert audit.action == "BILLER_CREATE"
    assert audit.reason == "NEW_BILLER"


def test_admin_can_disable_biller_and_audit_change(catalog_client):
    client, factory = catalog_client
    admin_id = uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=admin_id,
                full_name="Catalog Admin",
                phone_number="201000000002",
                national_id="ADMIN000002",
                password_hash="test-hash",
                role="ADMIN",
            )
        )
        session.commit()

    path = "/api/v1/billers/ELECTROCO/status"
    payload = {"is_active": False, "reason": "SERVICE_MAINTENANCE"}
    forbidden = client.patch(
        path,
        headers={"X-Actor-Role": "CUSTOMER"},
        json=payload,
    )
    assert forbidden.status_code == 403

    response = client.patch(
        path,
        headers={"X-Actor-Role": "ADMIN", "X-Actor-Id": str(admin_id)},
        json=payload,
    )

    assert response.status_code == 200
    catalog = client.get("/api/v1/billers")
    electroco = next(
        biller for biller in catalog.json() if biller["code"] == "ELECTROCO"
    )
    assert electroco["status"] == "UNAVAILABLE"
    assert electroco["services"] == []

    with factory() as session:
        biller = session.execute(
            select(Biller).where(Biller.code == "ELECTROCO")
        ).scalar_one()
        audit = session.execute(
            select(AuditLog).where(AuditLog.entity_id == biller.biller_id)
        ).scalar_one()

    assert biller.is_active is False
    assert audit.actor_id == admin_id
    assert audit.action == "BILLER_STATUS_UPDATE"
    assert audit.reason == "SERVICE_MAINTENANCE"
