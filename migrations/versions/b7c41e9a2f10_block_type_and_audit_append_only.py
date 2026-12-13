"""block types, wider audit actor, append-only audit log

Revision ID: b7c41e9a2f10
Revises: a3510b1cd5bc
"""
import sqlalchemy as sa
from alembic import op

revision = "b7c41e9a2f10"
down_revision = "a3510b1cd5bc"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # server_default fills existing rows, so NOT NULL can be added safely.
    op.add_column(
        "account_blocks",
        sa.Column("block_type", sa.String(20), nullable=False, server_default="MANUAL"),
    )
    # op.f() means "this is the final name, do not apply a naming convention".
    op.create_check_constraint(
        op.f("ck_account_blocks_type"),
        "account_blocks",
        "block_type IN ('MANUAL','VELOCITY')",
    )
    op.alter_column(
        "audit_logs",
        "actor_type",
        existing_type=sa.String(20),
        type_=sa.String(64),
        existing_nullable=False,
    )
    op.execute(
        """
        CREATE FUNCTION audit_append_only() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_logs is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_append_only
        BEFORE UPDATE OR DELETE ON audit_logs
        FOR EACH ROW EXECUTE FUNCTION audit_append_only()
        """
    )


def downgrade() -> None:
    # Reverse order. The trigger goes first because it depends on the function.
    op.execute("DROP TRIGGER trg_audit_append_only ON audit_logs")
    op.execute("DROP FUNCTION audit_append_only()")
    # Fails if any stored value exceeds 20 chars, rather than cutting audit data.
    op.alter_column(
        "audit_logs",
        "actor_type",
        existing_type=sa.String(64),
        type_=sa.String(20),
        existing_nullable=False,
    )
    op.drop_constraint(op.f("ck_account_blocks_type"), "account_blocks", type_="check")
    op.drop_column("account_blocks", "block_type")