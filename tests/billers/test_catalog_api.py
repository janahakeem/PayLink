from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.billers.models import Biller, BillerRequiredField, BillerService
from app.common.deps import get_session_factory
from app.main import app


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@pytest.fixture
def catalog_client():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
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
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_customer_catalog_lists_services_required_fields_and_unavailable_billers(
    catalog_client,
):
    response = catalog_client.get("/api/v1/billers")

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
