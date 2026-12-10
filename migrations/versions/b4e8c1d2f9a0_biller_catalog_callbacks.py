"""biller catalog and callbacks

Revision ID: b4e8c1d2f9a0
Revises: 9d3f0a2b6c11
"""

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "b4e8c1d2f9a0"
down_revision = "9d3f0a2b6c11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billers",
        sa.Column("biller_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(50), nullable=False, unique=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("protocol", sa.String(30), nullable=False),
        sa.Column("adapter_key", sa.String(60), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "biller_services",
        sa.Column("service_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "biller_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("billers.biller_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column(
            "min_amount", sa.Numeric(18, 2), nullable=False, server_default="0.00"
        ),
        sa.Column("max_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint("biller_id", "code", name="uq_biller_services_biller_code"),
        sa.CheckConstraint(
            "min_amount >= 0 AND max_amount >= min_amount",
            name="ck_biller_services_limits",
        ),
    )

    op.create_table(
        "biller_required_fields",
        sa.Column("field_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "service_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("biller_services.service_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("field_name", sa.String(80), nullable=False),
        sa.Column("field_type", sa.String(30), nullable=False, server_default="string"),
        sa.Column(
            "is_required", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.UniqueConstraint(
            "service_id", "field_name", name="uq_biller_fields_service_name"
        ),
    )

    op.create_table(
        "biller_callbacks",
        sa.Column("callback_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "biller_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("billers.biller_id"),
            nullable=False,
        ),
        sa.Column("event_id", sa.String(120), nullable=False),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.payment_id"),
            nullable=True,
        ),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("processing_status", sa.String(30), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "biller_id", "event_id", name="uq_biller_callbacks_biller_event"
        ),
        sa.CheckConstraint(
            "processing_status IN ('PROCESSED','DUPLICATE_IGNORED','FAILED')",
            name="ck_biller_callbacks_status",
        ),
    )

    op.create_foreign_key(
        "fk_payments_service",
        "payments",
        "biller_services",
        ["service_id"],
        ["service_id"],
        ondelete="RESTRICT",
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
    op.drop_table("biller_callbacks")
    op.drop_constraint("fk_payments_service", "payments", type_="foreignkey")
    op.drop_table("biller_required_fields")
    op.drop_table("biller_services")
    op.drop_table("billers")
