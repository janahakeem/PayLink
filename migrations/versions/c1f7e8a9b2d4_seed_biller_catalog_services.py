"""No-op revision; the preceding migration already creates and seeds the catalog.

Revision ID: c1f7e8a9b2d4
Revises: b4e8c1d2f9a0
"""

revision = "c1f7e8a9b2d4"
down_revision = "b4e8c1d2f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
