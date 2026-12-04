"""Unit tests for database-free seed classification and CSV table parsing."""

from pathlib import Path

import pytest

from inspection_trace.ingestion.errors import E_SEED_INPUT
from inspection_trace.models import Operator, Station
from inspection_trace.seed import SeedError, _classify, read_seed_tables

TRUTH_DIR = Path(__file__).resolve().parents[2] / "samples" / "truth"


def test_classify_reports_all_four_outcomes_without_mutating_inputs() -> None:
    source = {
        ("C10",): {"code": "C10", "name": "裁板", "seq": 1},
        ("C30",): {"code": "C30", "name": "鍍通孔", "seq": 3},
        ("C40",): {"code": "C40", "name": "內層線路", "seq": 4},
    }
    existing = {
        ("C10",): {"code": "C10", "name": "裁板", "seq": 1},
        ("C20",): {"code": "C20", "name": "機械鑽孔", "seq": 2},
        ("C40",): {"code": "C40", "name": "內層線路站", "seq": 4},
    }
    source_copy = {key: row.copy() for key, row in source.items()}
    existing_copy = {key: row.copy() for key, row in existing.items()}

    assert _classify(source, existing) == {
        ("C10",): "unchanged",
        ("C20",): "database_only",
        ("C30",): "new",
        ("C40",): "changed",
    }
    assert source == source_copy
    assert existing == existing_copy


def test_read_seed_tables_omits_database_owned_active_flags_and_marks_editable_fields() -> None:
    tables = {table.model: table for table in read_seed_tables(TRUTH_DIR)}
    station_table = tables[Station]
    operator_table = tables[Operator]

    assert station_table.columns == ("code", "name", "seq")
    assert station_table.editable == ("name", "seq")
    assert "active" not in station_table.columns
    assert ("C40",) in station_table.rows
    assert operator_table.columns == ("code",)
    assert "active" not in operator_table.columns
    assert ("OP-0001",) in operator_table.rows and len(operator_table.rows) == 12


def test_read_seed_tables_rejects_invalid_operator_code(tmp_path: Path) -> None:
    for csv_file in TRUTH_DIR.glob("*.csv"):
        (tmp_path / csv_file.name).write_bytes(csv_file.read_bytes())
    (tmp_path / "operators.csv").write_text("code\nOP-0001\nBAD-OP\n", encoding="utf-8")

    with pytest.raises(SeedError) as caught:
        read_seed_tables(tmp_path)

    assert caught.value.code == E_SEED_INPUT


def test_read_seed_tables_rejects_duplicate_keys(tmp_path: Path) -> None:
    for csv_file in TRUTH_DIR.glob("*.csv"):
        (tmp_path / csv_file.name).write_bytes(csv_file.read_bytes())
    stations = tmp_path / "stations.csv"
    lines = stations.read_text(encoding="utf-8").splitlines()
    stations.write_text("\n".join([*lines, lines[1]]) + "\n", encoding="utf-8")

    with pytest.raises(SeedError) as caught:
        read_seed_tables(tmp_path)

    assert caught.value.code == E_SEED_INPUT
