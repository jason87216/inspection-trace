"""Integration tests for operator master-table migration, seed loading, and import gating."""

from datetime import datetime
from importlib import import_module
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from generator.lab_report import sample_rows
from inspection_trace.ingestion.errors import E_REF_NOT_FOUND
from inspection_trace.ingestion.loader import import_file
from inspection_trace.models import ImportBatch, ImportErrorDetail, InspectionRecord, Operator
from inspection_trace.seed import apply_seed, read_seed_tables

pytestmark = pytest.mark.integration
SAMPLES = Path(__file__).resolve().parents[2] / "samples"
SAMPLE = SAMPLES / "files" / "MES_OLD_C40_1151103.csv"


def test_operator_migration_creates_empty_table_and_preserves_history(
    seeded_session: Session,
) -> None:
    migration = import_module("migrations.versions.e7f3c2d9a4b1_add_operator_master_table")
    lot, panel, point, machine, item, value, _, measured_at, _ = sample_rows()[0]

    with seeded_session.begin():
        batch = ImportBatch(
            file_name="legacy.csv",
            file_sha256="f" * 64,
            source_type="SRC_LEGACY",
            status="ACCEPT",
            total_rows=2,
            error_rows=0,
        )
        seeded_session.add(batch)
        seeded_session.flush()
        # Insert a format-valid unseeded code and a malformed legacy value into history.
        seeded_session.add_all(
            [
                InspectionRecord(
                    lot_no=lot,
                    station_code="C40",
                    item_code=item,
                    panel=int(panel),
                    point=int(point),
                    machine_code=machine,
                    value=float(value),
                    measured_at=datetime.fromisoformat(measured_at),
                    operator="OP-0099",
                    import_batch_id=batch.id,
                    source_row_no=2,
                ),
                InspectionRecord(
                    lot_no=lot,
                    station_code="C40",
                    item_code=item,
                    panel=int(panel) + 1,
                    point=int(point),
                    machine_code=machine,
                    value=float(value),
                    measured_at=datetime.fromisoformat(measured_at),
                    operator="LEGACY-BAD",
                    import_batch_id=batch.id,
                    source_row_no=3,
                ),
            ]
        )
        seeded_session.flush()

        connection = seeded_session.connection()
        with Operations.context(MigrationContext.configure(connection)):
            # Downgrade drops only operator; historical records and lot_move rows remain intact.
            migration.downgrade()
            assert connection.scalar(text("SELECT to_regclass('operator')")) is None
            assert connection.scalar(text("SELECT count(*) FROM inspection_record")) == 2

            # Upgrade creates an empty operator table without promoting historical values.
            migration.upgrade()
            assert connection.scalar(text("SELECT count(*) FROM operator")) == 0
            assert connection.scalar(text("SELECT count(*) FROM inspection_record")) == 2
            assert (
                connection.scalar(
                    text("SELECT count(*) FROM inspection_record WHERE operator = 'LEGACY-BAD'")
                )
                == 1
            )

    # Authoritative operators are loaded via seed; unseeded historical codes stay absent.
    apply_seed(seeded_session, read_seed_tables(SAMPLES / "truth"))
    with seeded_session.begin():
        codes = set(seeded_session.scalars(select(Operator.code)))
        assert len(codes) == 12
        assert "OP-0001" in codes
        assert "OP-0099" not in codes
        assert "LEGACY-BAD" not in codes


def test_deactivated_operator_stays_inactive_after_seed_and_blocks_imports(
    seeded_session: Session,
) -> None:
    with seeded_session.begin():
        for row in seeded_session.scalars(select(Operator)):
            row.active = False

    # Re-running seed must never reactivate deactivated operators.
    apply_seed(seeded_session, read_seed_tables(SAMPLES / "truth"))
    with seeded_session.begin():
        assert all(not row.active for row in seeded_session.scalars(select(Operator)))

    batch_id = import_file(seeded_session, SAMPLE.name, SAMPLE.read_bytes())

    with seeded_session.begin():
        batch = seeded_session.get_one(ImportBatch, batch_id)
        errors = list(
            seeded_session.scalars(
                select(ImportErrorDetail).where(ImportErrorDetail.import_batch_id == batch_id)
            )
        )
        assert batch.status == "REJECT"
        assert errors and all(error.code == E_REF_NOT_FOUND for error in errors)
