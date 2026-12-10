"""payments table, retry_count, and ledger link

Revision ID: 7a1c2e9f4b10
Revises: d6daa18429c5
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "7a1c2e9f4b10"
down_revision = "d6daa18429c5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payments",
        sa.Column("payment_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "wallet_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("wallets.wallet_id"),
            nullable=False,
        ),
        sa.Column("service_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "agent_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.user_id"),
            nullable=True,
        ),
        sa.Column("idempotency_key", sa.String(100), nullable=False),
        sa.Column("bill_reference", sa.String(100), nullable=False),
        sa.Column("amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("service_fee", sa.Numeric(18, 2), nullable=False),
        sa.Column("total_amount", sa.Numeric(18, 2), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "wallet_id", "idempotency_key", name="uq_payments_wallet_key"
        ),
        sa.CheckConstraint(
            "status IN ('INITIATED','REJECTED','FUNDS_HELD','SENT_TO_BILLER',"
            "'COMPLETED','FAILED','UNKNOWN','REFUNDED')",
            name="ck_payments_status",
        ),
        sa.CheckConstraint(
            "amount > 0 AND service_fee >= 0 AND total_amount = amount + service_fee",
            name="ck_payments_totals",
        ),
        sa.CheckConstraint("retry_count >= 0", name="ck_payments_retry"),
    )
    # Holds and captures point at a payment. The baseline is not edited; this FK is added here.
    op.create_foreign_key(
        "fk_ledger_payment",
        "ledger_entries",
        "payments",
        ["payment_id"],
        ["payment_id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_ledger_payment", "ledger_entries", type_="foreignkey")
    op.drop_table("payments")
