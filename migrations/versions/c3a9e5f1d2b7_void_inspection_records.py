"""void inspection records instead of deleting them

Revision ID: c3a9e5f1d2b7
Revises: 755d1d8eb168
Create Date: 2026-12-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c3a9e5f1d2b7"
down_revision: str | Sequence[str] | None = "755d1d8eb168"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KEY = ["lot_no", "station_code", "item_code", "panel", "point"]


def upgrade() -> None:
    op.add_column(
        "inspection_record", sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("inspection_record", sa.Column("voided_by", sa.String(50), nullable=True))
    op.add_column("inspection_record", sa.Column("void_reason", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_inspection_record_void_fields"),
        "inspection_record",
        "(voided_at IS NULL) = (voided_by IS NULL) AND (voided_at IS NULL) = (void_reason IS NULL)",
    )
    op.drop_constraint("uq_inspection_record_measurement", "inspection_record", type_="unique")
    op.create_index(
        "uq_inspection_record_measurement",
        "inspection_record",
        KEY,
        unique=True,
        postgresql_where=sa.text("voided_at IS NULL"),
        postgresql_nulls_not_distinct=True,
    )


def downgrade() -> None:
    voided = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM inspection_record WHERE voided_at IS NOT NULL")
    )
    if voided:
        # The old schema cannot hold a voided row next to its correction; refuse rather than
        # delete measurement history.
        raise RuntimeError(f"{voided} voided inspection records exist; downgrade would lose them")
    op.drop_index("uq_inspection_record_measurement", table_name="inspection_record")
    op.create_unique_constraint(
        "uq_inspection_record_measurement",
        "inspection_record",
        KEY,
        postgresql_nulls_not_distinct=True,
    )
    op.drop_constraint(op.f("ck_inspection_record_void_fields"), "inspection_record", type_="check")
    op.drop_column("inspection_record", "void_reason")
    op.drop_column("inspection_record", "voided_by")
    op.drop_column("inspection_record", "voided_at")
