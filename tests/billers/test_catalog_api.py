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


def test_catalog_endpoints_are_in_openapi(catalog_client):
    client, _ = catalog_client
    response = client.get("/openapi.json")

    assert response.status_code == 200
    paths = response.json()["paths"]
    assert set(paths["/api/v1/billers"]) == {"get", "post"}
    assert set(paths["/api/v1/billers/{biller_code}"]) == {"put"}
    assert set(paths["/api/v1/billers/{biller_code}/status"]) == {"patch"}
    assert set(paths["/api/v1/billers/{biller_code}/services"]) == {"post"}
    assert set(paths["/api/v1/billers/{biller_code}/services/{service_code}"]) == {
        "put"
    }
    assert set(
        paths["/api/v1/billers/{biller_code}/services/{service_code}/status"]
    ) == {"patch"}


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


def test_admin_can_edit_biller_and_audit_change(catalog_client):
    client, factory = catalog_client
    admin_id = uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=admin_id,
                full_name="Catalog Admin",
                phone_number="201000000003",
                national_id="ADMIN000003",
                password_hash="test-hash",
                role="ADMIN",
            )
        )
        session.commit()

    response = client.put(
        "/api/v1/billers/ELECTROCO",
        headers={"X-Actor-Role": "ADMIN", "X-Actor-Id": str(admin_id)},
        json={
            "name": "ElectroCo Egypt",
            "protocol": "REST_JSON",
            "adapter_key": "electroco",
            "reason": "BILLER_PROFILE_UPDATE",
        },
    )

    assert response.status_code == 200
    assert response.json()["name"] == "ElectroCo Egypt"
    with factory() as session:
        biller = session.execute(
            select(Biller).where(Biller.code == "ELECTROCO")
        ).scalar_one()
        audit = session.execute(
            select(AuditLog).where(AuditLog.entity_id == biller.biller_id)
        ).scalar_one()

    assert biller.name == "ElectroCo Egypt"
    assert audit.actor_id == admin_id
    assert audit.action == "BILLER_UPDATE"
    assert audit.reason == "BILLER_PROFILE_UPDATE"


def test_admin_can_manage_services_and_catalog_shows_only_active_services(
    catalog_client,
):
    client, factory = catalog_client
    admin_id = uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=admin_id,
                full_name="Catalog Admin",
                phone_number="201000000004",
                national_id="ADMIN000004",
                password_hash="test-hash",
                role="ADMIN",
            )
        )
        session.commit()
    headers = {"X-Actor-Role": "ADMIN", "X-Actor-Id": str(admin_id)}
    service_path = "/api/v1/billers/ELECTROCO/services"

    created = client.post(
        service_path,
        headers=headers,
        json={
            "code": "PREPAID",
            "name": "Prepaid electricity",
            "min_amount": "10.00",
            "max_amount": "5000.00",
            "required_fields": [
                {
                    "field_name": "phone_number",
                    "field_type": "string",
                    "is_required": True,
                }
            ],
            "reason": "NEW_SERVICE",
        },
    )
    assert created.status_code == 201

    invalid_update = client.put(
        f"{service_path}/ELECTRICITY",
        headers=headers,
        json={
            "name": "Electricity",
            "min_amount": "10.00",
            "max_amount": "5.00",
            "required_fields": [],
            "reason": "INVALID_LIMITS",
        },
    )
    assert invalid_update.status_code == 422

    updated = client.put(
        f"{service_path}/ELECTRICITY",
        headers=headers,
        json={
            "name": "Electricity bill",
            "min_amount": "10.00",
            "max_amount": "9000.00",
            "required_fields": [
                {
                    "field_name": "meter_number",
                    "field_type": "string",
                    "is_required": True,
                },
                {
                    "field_name": "account_phone",
                    "field_type": "string",
                    "is_required": False,
                },
            ],
            "reason": "SERVICE_LIMIT_UPDATE",
        },
    )
    assert updated.status_code == 200

    disabled = client.patch(
        f"{service_path}/PREPAID/status",
        headers=headers,
        json={"is_active": False, "reason": "SERVICE_PAUSED"},
    )
    assert disabled.status_code == 200

    catalog = client.get("/api/v1/billers")
    electroco = next(
        biller for biller in catalog.json() if biller["code"] == "ELECTROCO"
    )
    assert [service["code"] for service in electroco["services"]] == ["ELECTRICITY"]
    electricity = electroco["services"][0]
    assert electricity["name"] == "Electricity bill"
    assert electricity["min_amount"] == "10.00"
    assert electricity["max_amount"] == "9000.00"
    assert electricity["required_fields"] == [
        {
            "field_name": "meter_number",
            "field_type": "string",
            "is_required": True,
        }
    ]

    with factory() as session:
        biller = session.execute(
            select(Biller).where(Biller.code == "ELECTROCO")
        ).scalar_one()
        services = session.execute(
            select(BillerService).where(BillerService.biller_id == biller.biller_id)
        ).scalars().all()
        prepaid = next(service for service in services if service.code == "PREPAID")
        electricity = next(
            service for service in services if service.code == "ELECTRICITY"
        )
        fields = session.execute(
            select(BillerRequiredField).where(
                BillerRequiredField.service_id == electricity.service_id
            )
        ).scalars().all()
        service_audits = session.execute(
            select(AuditLog).where(
                AuditLog.entity_id.in_([prepaid.service_id, electricity.service_id])
            )
        ).scalars().all()

    assert prepaid.is_active is False
    assert electricity.min_amount == Decimal("10.00")
    assert electricity.max_amount == Decimal("9000.00")
    assert {field.field_name for field in fields} == {"meter_number", "account_phone"}
    assert {audit.action for audit in service_audits} == {
        "BILLER_SERVICE_CREATE",
        "BILLER_SERVICE_UPDATE",
        "BILLER_SERVICE_STATUS_UPDATE",
    }
