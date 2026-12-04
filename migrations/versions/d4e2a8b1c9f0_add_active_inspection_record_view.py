"""add active_inspection_record view for non-voided business queries

Revision ID: d4e2a8b1c9f0
Revises: c3a9e5f1d2b7
Create Date: 2026-12-04
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d4e2a8b1c9f0"
down_revision: str | Sequence[str] | None = "c3a9e5f1d2b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE VIEW active_inspection_record AS
        SELECT id, lot_no, station_code, machine_code, item_code, panel, point,
               value, measured_at, operator, import_batch_id, source_row_no
        FROM inspection_record
        WHERE voided_at IS NULL
        """
    )


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS active_inspection_record")
