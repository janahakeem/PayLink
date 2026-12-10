"""fee rules, promotions, notifications, and reconciliation tables

Revision ID: e4b7c2d9a103
Revises: 9d3f0a2b6c11
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "e4b7c2d9a103"
down_revision = "9d3f0a2b6c11"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fee_rules",
        sa.Column("fee_rule_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("biller_code", sa.String(60), nullable=False, unique=True),
        sa.Column("rule_name", sa.String(60), nullable=False),
        sa.Column("fee_type", sa.String(20), nullable=False),
        sa.Column("fee_value", sa.Numeric(18, 4), nullable=False),
        sa.Column("minimum_fee", sa.Numeric(18, 2), nullable=True),
        sa.Column("tier_threshold", sa.Numeric(18, 2), nullable=True),
        sa.Column("fee_above_threshold", sa.Numeric(18, 2), nullable=True),
        sa.Column(
            "commission_rate",
            sa.Numeric(6, 4),
            nullable=False,
            server_default="0.4000",
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "fee_type IN ('fixed','percentage','tiered')",
            name="ck_fee_rules_type",
        ),
        sa.CheckConstraint("fee_value >= 0", name="ck_fee_rules_value_nonneg"),
        sa.CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name="ck_fee_rules_commission_rate",
        ),
    )

    op.execute(
        """
        INSERT INTO fee_rules (
            fee_rule_id, biller_code, rule_name, fee_type, fee_value,
            minimum_fee, tier_threshold, fee_above_threshold, commission_rate, is_active
        )
        VALUES
        ('10000000-0000-0000-0000-000000000001', 'ElectroCo', 'electricity', 'fixed', 2.5000, NULL, NULL, NULL, 0.4000, true),
        ('10000000-0000-0000-0000-000000000002', 'AquaCo', 'water', 'fixed', 2.5000, NULL, NULL, NULL, 0.4000, true),
        ('10000000-0000-0000-0000-000000000003', 'TopUpNet', 'mobile_topup', 'percentage', 0.0150, 1.00, NULL, NULL, 0.4000, true),
        ('10000000-0000-0000-0000-000000000004', 'NetCo', 'internet', 'tiered', 2.0000, NULL, 200.00, 4.00, 0.4000, true)
        """
    )

    op.create_table(
        "fee_promotions",
        sa.Column("promotion_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("biller_code", sa.String(60), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("end_date >= start_date", name="ck_fee_promotions_dates"),
    )

    op.create_table(
        "notifications",
        sa.Column("notification_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "payment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("payments.payment_id"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.user_id"),
            nullable=False,
        ),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("delivery_status", sa.String(20), nullable=False),
        sa.Column(
            "attempt_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("last_failure_reason", sa.Text(), nullable=True),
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
        sa.CheckConstraint(
            "channel IN ('SMS','EMAIL','PUSH')", name="ck_notifications_channel"
        ),
        sa.CheckConstraint(
            "delivery_status IN ('PENDING','DELIVERED','UNDELIVERED')",
            name="ck_notifications_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_notifications_attempts"),
    )
    op.create_index("ix_notifications_payment", "notifications", ["payment_id"])
    op.create_index("ix_notifications_user", "notifications", ["user_id"])

    op.create_table(
        "reconciliation_reports",
        sa.Column("report_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("biller_code", sa.String(60), nullable=False),
        sa.Column("file_date", sa.Date(), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=False),
        sa.Column("file_status", sa.String(20), nullable=False),
        sa.Column("flag_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "biller_code", "file_date", "file_hash", name="uq_recon_report_file"
        ),
        sa.CheckConstraint(
            "file_status IN ('VALID','FLAGGED')", name="ck_recon_report_status"
        ),
    )

    op.create_table(
        "reconciliation_differences",
        sa.Column("difference_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("reconciliation_reports.report_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("difference_type", sa.String(40), nullable=False),
        sa.Column("payment_reference", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "difference_type IN "
            "('MISMATCH','UNMATCHED_BILLER_RECORD','MISSING_FROM_SETTLEMENT')",
            name="ck_recon_diff_type",
        ),
    )
    op.create_index(
        "ix_recon_diff_report", "reconciliation_differences", ["report_id"]
    )

    op.create_table(
        "reconciliation_resolutions",
        sa.Column("resolution_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("reconciliation_reports.report_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("payment_reference", sa.String(100), nullable=False),
        sa.Column("target_status", sa.String(30), nullable=False),
        sa.Column("reason_code", sa.String(60), nullable=False),
        sa.CheckConstraint(
            "target_status IN ('COMPLETED','FAILED')",
            name="ck_recon_res_target_status",
        ),
    )
    op.create_index(
        "ix_recon_res_report", "reconciliation_resolutions", ["report_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_recon_res_report", table_name="reconciliation_resolutions")
    op.drop_table("reconciliation_resolutions")
    op.drop_index("ix_recon_diff_report", table_name="reconciliation_differences")
    op.drop_table("reconciliation_differences")
    op.drop_table("reconciliation_reports")
    op.drop_index("ix_notifications_user", table_name="notifications")
    op.drop_index("ix_notifications_payment", table_name="notifications")
    op.drop_table("notifications")
    op.drop_table("fee_promotions")
    op.drop_table("fee_rules")
