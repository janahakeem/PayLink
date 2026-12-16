"""payment state history and refund requests

Revision ID: c2d9e4f1a7b3
Revises: b7c41e9a2f10
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "c2d9e4f1a7b3"
down_revision = "b7c41e9a2f10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payment_state_history",
        sa.Column("change_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.payment_id"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(30), nullable=True),
        sa.Column("to_status", sa.String(30), nullable=False),
        sa.Column("reason", sa.String(60), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "to_status IN ('INITIATED','REJECTED','FUNDS_HELD','SENT_TO_BILLER',"
            "'COMPLETED','FAILED','UNKNOWN','REFUNDED')",
            name="ck_history_to_status",
        ),
    )
    op.create_index(
        "ix_payment_state_history_payment_id", "payment_state_history", ["payment_id"]
    )
    op.create_table(
        "refund_requests",
        sa.Column("refund_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.payment_id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "decided_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.user_id"),
            nullable=True,
        ),
        sa.Column("decision_reason_code", sa.String(60), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING','APPROVED','REJECTED')", name="ck_refund_status"
        ),
    )


def downgrade() -> None:
    op.drop_table("refund_requests")
    op.drop_index("ix_payment_state_history_payment_id", table_name="payment_state_history")
    op.drop_table("payment_state_history")