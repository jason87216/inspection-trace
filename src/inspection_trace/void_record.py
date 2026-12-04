"""Void a wrong inspection measurement so a corrected value can be imported.

The row is kept with its original value; queries, SPC and comparisons skip voided rows.
Voiding cannot be undone. Usage:

    uv run python -m inspection_trace.void_record 101 --by OP-0001 --reason "probe contact"
"""

import argparse
import sys
from datetime import UTC, datetime

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from inspection_trace.db import get_engine
from inspection_trace.models import InspectionRecord


class VoidError(Exception):
    """The measurement cannot be voided; the message says why."""


def void_record(session: Session, record_id: int, voided_by: str, reason: str) -> InspectionRecord:
    """Mark one valid measurement as voided and return it."""
    voided_by, reason = voided_by.strip(), reason.strip()
    if not voided_by or not reason:
        raise VoidError("作廢人與作廢原因都必須填寫")
    if len(voided_by) > 50:
        raise VoidError("作廢人不可超過 50 個字元")
    with session.begin():
        record = session.get(InspectionRecord, record_id, with_for_update=True)
        if record is None:
            raise VoidError(f"找不到量測 #{record_id}")
        if record.voided_at is not None:
            raise VoidError(f"量測 #{record_id} 已於 {record.voided_at:%Y-%m-%d %H:%M} 作廢")
        record.voided_at = datetime.now(UTC)
        record.voided_by = voided_by
        record.void_reason = reason
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("record_id", type=int)
    parser.add_argument("--by", required=True, help="Who voids the measurement.")
    parser.add_argument("--reason", required=True, help="Why the measurement is wrong.")
    args = parser.parse_args()
    try:
        with Session(get_engine()) as session:
            record = void_record(session, args.record_id, args.by, args.reason)
            print(
                f"已作廢量測 #{record.id}（{record.lot_no} {record.item_code} "
                f"第 {record.panel} 片，原值 {record.value:g}）。"
            )
        return 0
    except VoidError as exc:
        print(exc, file=sys.stderr)
    except SQLAlchemyError:
        print("資料庫錯誤：請確認連線與資料表版本", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
