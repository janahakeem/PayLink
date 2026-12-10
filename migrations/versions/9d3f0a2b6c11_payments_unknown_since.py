"""payments: unknown_since for retry timing

Revision ID: 9d3f0a2b6c11
Revises: 7a1c2e9f4b10
"""

import sqlalchemy as sa
from alembic import op

revision = "9d3f0a2b6c11"
down_revision = "7a1c2e9f4b10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payments",
        sa.Column("unknown_since", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_payments_unknown_since",
        "payments",
        "status <> 'UNKNOWN' OR unknown_since IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_payments_unknown_since", "payments", type_="check")
    op.drop_column("payments", "unknown_since")
