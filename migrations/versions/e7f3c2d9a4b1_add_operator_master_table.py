"""add operator master table (populated via seed, no historical backfill)

Revision ID: e7f3c2d9a4b1
Revises: d4e2a8b1c9f0
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7f3c2d9a4b1"
down_revision: str | Sequence[str] | None = "d4e2a8b1c9f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Create only the empty master table without backfilling from history, so unverified or
    # inactive historical codes are never auto-promoted. Existing databases must run `seed`
    # after upgrading to load the authoritative operator list.
    op.create_table(
        "operator",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.CheckConstraint("code ~ '^OP-[0-9]{4}$'", name=op.f("ck_operator_code_format")),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_operator")),
    )


def downgrade() -> None:
    op.drop_table("operator")
