"""seed biller catalog and link payments to services

Revision ID: c1f7e8a9b2d4
Revises: b4e8c1d2f9a0
"""

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c1f7e8a9b2d4"
down_revision = "b4e8c1d2f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_foreign_key(
        "fk_payments_service",
        "payments",
        "biller_services",
        ["service_id"],
        ["service_id"],
    )

    billers = sa.table(
        "billers",
        sa.column("biller_id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String(50)),
        sa.column("name", sa.String(120)),
        sa.column("protocol", sa.String(30)),
        sa.column("adapter_key", sa.String(60)),
        sa.column("is_active", sa.Boolean()),
    )
    op.bulk_insert(
        billers,
        [
            {
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000201"),
                "code": "ELECTROCO",
                "name": "ElectroCo",
                "protocol": "REST_JSON",
                "adapter_key": "electroco",
                "is_active": True,
            },
            {
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000202"),
                "code": "AQUACO",
                "name": "AquaCo",
                "protocol": "SOAP_XML",
                "adapter_key": "aquaco",
                "is_active": True,
            },
            {
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000203"),
                "code": "TOPUPNET",
                "name": "TopUpNet",
                "protocol": "ASYNC_CALLBACK",
                "adapter_key": "topupnet",
                "is_active": True,
            },
            {
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000204"),
                "code": "NETCO",
                "name": "NetCo",
                "protocol": "BATCH_FILE",
                "adapter_key": "netco",
                "is_active": False,
            },
        ],
    )

    services = sa.table(
        "biller_services",
        sa.column("service_id", postgresql.UUID(as_uuid=True)),
        sa.column("biller_id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String(60)),
        sa.column("name", sa.String(120)),
        sa.column("min_amount", sa.Numeric(18, 2)),
        sa.column("max_amount", sa.Numeric(18, 2)),
        sa.column("is_active", sa.Boolean()),
    )
    op.bulk_insert(
        services,
        [
            {
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000211"),
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000201"),
                "code": "ELECTRICITY",
                "name": "Electricity",
                "min_amount": 5,
                "max_amount": 10000,
                "is_active": True,
            },
            {
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000212"),
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000202"),
                "code": "WATER",
                "name": "Water",
                "min_amount": 5,
                "max_amount": 10000,
                "is_active": True,
            },
            {
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000213"),
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000203"),
                "code": "MOBILE_TOPUP",
                "name": "Mobile top-up",
                "min_amount": 5,
                "max_amount": 10000,
                "is_active": True,
            },
            {
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000214"),
                "biller_id": uuid.UUID("00000000-0000-0000-0000-000000000204"),
                "code": "BATCH_PAYMENT",
                "name": "Batch payment",
                "min_amount": 5,
                "max_amount": 10000,
                "is_active": False,
            },
        ],
    )

    required_fields = sa.table(
        "biller_required_fields",
        sa.column("field_id", postgresql.UUID(as_uuid=True)),
        sa.column("service_id", postgresql.UUID(as_uuid=True)),
        sa.column("field_name", sa.String(80)),
        sa.column("field_type", sa.String(30)),
        sa.column("is_required", sa.Boolean()),
    )
    op.bulk_insert(
        required_fields,
        [
            {
                "field_id": uuid.UUID("00000000-0000-0000-0000-000000000221"),
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000211"),
                "field_name": "meter_number",
                "field_type": "string",
                "is_required": True,
            },
            {
                "field_id": uuid.UUID("00000000-0000-0000-0000-000000000222"),
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000212"),
                "field_name": "meter_number",
                "field_type": "string",
                "is_required": True,
            },
            {
                "field_id": uuid.UUID("00000000-0000-0000-0000-000000000223"),
                "service_id": uuid.UUID("00000000-0000-0000-0000-000000000213"),
                "field_name": "phone_number",
                "field_type": "string",
                "is_required": True,
            },
        ],
    )


def downgrade() -> None:
    op.drop_constraint("fk_payments_service", "payments", type_="foreignkey")
    op.execute(
        """
        UPDATE payments
        SET service_id = NULL
        WHERE service_id IN (
            '00000000-0000-0000-0000-000000000211',
            '00000000-0000-0000-0000-000000000212',
            '00000000-0000-0000-0000-000000000213',
            '00000000-0000-0000-0000-000000000214'
        )
        """
    )
    op.execute(
        """
        DELETE FROM biller_required_fields
        WHERE field_id IN (
            '00000000-0000-0000-0000-000000000221',
            '00000000-0000-0000-0000-000000000222',
            '00000000-0000-0000-0000-000000000223'
        )
        """
    )
    op.execute(
        """
        DELETE FROM biller_services
        WHERE service_id IN (
            '00000000-0000-0000-0000-000000000211',
            '00000000-0000-0000-0000-000000000212',
            '00000000-0000-0000-0000-000000000213',
            '00000000-0000-0000-0000-000000000214'
        )
        """
    )
    op.execute(
        """
        DELETE FROM billers
        WHERE biller_id IN (
            '00000000-0000-0000-0000-000000000201',
            '00000000-0000-0000-0000-000000000202',
            '00000000-0000-0000-0000-000000000203',
            '00000000-0000-0000-0000-000000000204'
        )
        """
    )
