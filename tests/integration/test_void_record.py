"""Voiding keeps the wrong measurement, hides it from queries and lets a correction import."""

import csv
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from inspection_trace.ingestion.loader import import_file
from inspection_trace.models import ImportBatch, InspectionRecord
from inspection_trace.services.compare import compare_groups
from inspection_trace.services.records import records
from inspection_trace.void_record import VoidError, void_record

pytestmark = pytest.mark.integration
SAMPLE = Path(__file__).resolve().parents[2] / "samples" / "files" / "MES_OLD_C40_1151103.csv"


def _import_sample(session: Session) -> InspectionRecord:
    batch_id = import_file(session, SAMPLE.name, SAMPLE.read_bytes())
    with session.begin():
        record = session.scalar(
            select(InspectionRecord).where(
                InspectionRecord.import_batch_id == batch_id, InspectionRecord.source_row_no == 2
            )
        )
        session.expunge(record)
    return record


def test_voided_record_is_kept_but_hidden_from_queries(seeded_session: Session) -> None:
    record = _import_sample(seeded_session)
    start = record.measured_at - timedelta(days=1)
    end = record.measured_at + timedelta(days=1)

    void_record(seeded_session, record.id, "OP-0001", "探針接觸不良")

    with seeded_session.begin():
        stored = seeded_session.get(InspectionRecord, record.id)
        assert stored.value == record.value
        assert (stored.voided_by, stored.void_reason) == ("OP-0001", "探針接觸不良")
        assert stored.voided_at is not None
        page = records(seeded_session, station_code="C40")
        assert page.total == 5
        assert record.id not in {item.id for item in page.items}
        groups = compare_groups(seeded_session, record.item_code, start, end, "machine")
        assert sum(group.count for group in groups) == 5


def test_corrected_value_imports_after_void(seeded_session: Session) -> None:
    record = _import_sample(seeded_session)
    rows = list(csv.reader(SAMPLE.read_text(encoding="cp950").splitlines()))
    rows[1][5] = str(record.value + 1)
    corrected = "\n".join(",".join(row) for row in rows).encode("cp950")

    void_record(seeded_session, record.id, "OP-0001", "重新量測")
    batch_id = import_file(seeded_session, "corrected.csv", corrected)

    with seeded_session.begin():
        assert seeded_session.get(ImportBatch, batch_id).status == "ACCEPT"
        same_key = list(
            seeded_session.scalars(
                select(InspectionRecord).where(
                    InspectionRecord.lot_no == record.lot_no,
                    InspectionRecord.item_code == record.item_code,
                    InspectionRecord.panel == record.panel,
                    InspectionRecord.point == record.point,
                )
            )
        )
        assert sorted((row.value, row.voided_at is None) for row in same_key) == [
            (record.value, False),
            (record.value + 1, True),
        ]


def test_void_rejects_missing_repeated_and_blank_requests(seeded_session: Session) -> None:
    record = _import_sample(seeded_session)

    with pytest.raises(VoidError):
        void_record(seeded_session, record.id, "OP-0001", "   ")
    with pytest.raises(VoidError):
        void_record(seeded_session, 999_999_999, "OP-0001", "不存在")

    void_record(seeded_session, record.id, "OP-0001", "第一次作廢")
    with pytest.raises(VoidError):
        void_record(seeded_session, record.id, "OP-0002", "第二次作廢")
    with seeded_session.begin():
        assert seeded_session.get(InspectionRecord, record.id).voided_by == "OP-0001"


def test_database_rejects_partial_void_fields(seeded_session: Session) -> None:
    record = _import_sample(seeded_session)
    with pytest.raises(IntegrityError, match="ck_inspection_record_void_fields"):
        with seeded_session.begin():
            stored = seeded_session.get(InspectionRecord, record.id)
            stored.voided_at = datetime.now(UTC)
