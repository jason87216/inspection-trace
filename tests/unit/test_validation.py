"""Unit tests for pure row validation without database or file access."""

from datetime import datetime

import pytest

from inspection_trace.ingestion.errors import (
    E_DATE_INVALID,
    E_LOT_FORMAT,
    E_NOT_NUMERIC,
    E_OPERATOR_FORMAT,
    E_OUT_OF_PHYSICAL_RANGE,
    E_REF_NOT_FOUND,
    E_REQUIRED_MISSING,
    E_UNIT_UNKNOWN,
)
from inspection_trace.ingestion.mapping import (
    SRC_LEGACY,
    SRC_MACHINE,
    SRC_MANUAL,
    SRC_STATION,
    ImportSheet,
)
from inspection_trace.ingestion.normalization import TAIPEI
from inspection_trace.ingestion.readers import CsvRow, ExcelRow
from inspection_trace.ingestion.templates import SRC_TEMPLATE
from inspection_trace.ingestion.validation import (
    ImportIssue,
    MasterData,
    Measurement,
    validate_row,
)
from inspection_trace.models import InspectionItem, Lot, LotMove, Machine

VALID_FROM = datetime(2026, 11, 1, 0, 0, tzinfo=TAIPEI)
VALID_TO = datetime(2026, 11, 10, 0, 0, tzinfo=TAIPEI)
MEASURED_AT = datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)


def _master(**overrides: object) -> MasterData:
    defaults: dict[str, object] = {
        "lots": {
            "L261102A001": Lot(
                lot_no="L261102A001",
                lot_type="production",
                part_no="PN-001",
                panel_count=20,
                released_at=VALID_FROM,
            ),
            "ABF-3619": Lot(lot_no="ABF-3619", lot_type="material", kind="ABF"),
        },
        "active_parts": {"PN-001"},
        "active_stations": {"C40", "C50"},
        "machines": {
            "LIN-01": Machine(
                code="LIN-01",
                station_code="C40",
                valid_from=VALID_FROM,
                valid_to=VALID_TO,
            ),
            "AOI-01": Machine(
                code="AOI-01",
                station_code="C50",
                valid_from=VALID_FROM,
                valid_to=None,
            ),
        },
        "items": {
            "CORE_LW": InspectionItem(
                code="CORE_LW",
                name="內層線寬",
                station_code="C40",
                kind="continuous",
                unit="μm",
                lsl=45.0,
                target=50.0,
                usl=55.0,
                physical_min=0.0,
                active=True,
            ),
            "DEFECT_CNT": InspectionItem(
                code="DEFECT_CNT",
                name="缺陷數",
                station_code="C50",
                kind="count",
                unit="pcs",
                lsl=None,
                target=None,
                usl=3.0,
                physical_min=0.0,
                active=True,
            ),
        },
        "items_by_name": {},
        "moves": {
            ("L261102A001", "C40"): LotMove(
                lot_no="L261102A001",
                station_code="C40",
                machine_code="LIN-01",
                start_at=VALID_FROM,
                end_at=MEASURED_AT,
                operator="OP-0001",
            ),
            ("L261102A001", "C50"): LotMove(
                lot_no="L261102A001",
                station_code="C50",
                machine_code="AOI-01",
                start_at=VALID_FROM,
                end_at=MEASURED_AT,
                operator="OP-0002",
            ),
        },
        "active_operators": {"OP-0001", "OP-0002"},
    }
    defaults.update(overrides)
    if not defaults["items_by_name"]:
        defaults["items_by_name"] = {
            (item.station_code, item.name): item for item in defaults["items"].values()
        }
    return MasterData(**defaults)


def _template_sheet(
    fields: tuple[str, ...],
    *,
    source_type: str = SRC_TEMPLATE,
    points: tuple[str, ...] = ("value",),
    date_format: str = "auto",
    default_unit: str | None = None,
) -> ImportSheet:
    headers = tuple(field.upper() for field in fields)
    return ImportSheet(
        source_type=source_type,
        header=CsvRow(1, headers),
        rows=(),
        positions={field: idx for idx, field in enumerate(fields)},
        points=points,
        unused_columns=(),
        date_format=date_format,
        default_unit=default_unit,
    )


def _continuous_row(**overrides: object) -> tuple[ImportSheet, ExcelRow]:
    fields = (
        "lot_no",
        "panel",
        "point",
        "machine_code",
        "item_code",
        "value",
        "unit",
        "time",
        "operator",
    )
    values: dict[str, object] = {
        "lot_no": "L261102A001",
        "panel": "1",
        "point": "1",
        "machine_code": "LIN-01",
        "item_code": "CORE_LW",
        "value": "50.0025",
        "unit": "μm",
        "time": "2026-11-02 08:30:00",
        "operator": "OP-0001",
    }
    values.update(overrides)
    sheet = _template_sheet(fields)
    row = ExcelRow(2, tuple(values[field] for field in fields))
    return sheet, row


def test_validate_row_normalizes_valid_continuous_measurement() -> None:
    sheet, row = _continuous_row(lot_no=" L261102 A001 ", value="1.9685", unit="mil")
    result = validate_row(sheet, row, _master())

    assert isinstance(result, list) and len(result) == 1
    record = result[0]
    assert isinstance(record, Measurement)
    assert (record.lot_no, record.station_code, record.item_code, record.panel, record.point) == (
        "L261102A001",
        "C40",
        "CORE_LW",
        1,
        1,
    )
    assert record.value == 50.0
    assert record.measured_at == MEASURED_AT


@pytest.mark.parametrize(
    ("timestamp", "accepted"),
    [
        # Machine validity is half-open [valid_from, valid_to)
        ("2026-10-31 23:59:59", False),
        ("2026-11-01 00:00:00", True),
        ("2026-11-09 23:59:59", True),
        ("2026-11-10 00:00:00", False),
    ],
)
def test_machine_valid_period_is_half_open(timestamp: str, accepted: bool) -> None:
    sheet, row = _continuous_row(time=timestamp)
    result = validate_row(sheet, row, _master())

    if accepted:
        assert isinstance(result, list)
    else:
        assert isinstance(result, ImportIssue)
        assert (result.column, result.code) == ("MACHINE_CODE", E_REF_NOT_FOUND)


@pytest.mark.parametrize(
    ("override_key", "override_value", "expected_column"),
    [
        ("active_parts", set(), "LOT_NO"),
        ("active_stations", {"C50"}, "MACHINE_CODE"),
        (
            "items",
            {
                "CORE_LW": InspectionItem(
                    code="CORE_LW",
                    name="內層線寬",
                    station_code="C40",
                    kind="continuous",
                    unit="μm",
                    lsl=45.0,
                    target=50.0,
                    usl=55.0,
                    physical_min=0.0,
                    active=False,
                )
            },
            "ITEM_CODE",
        ),
    ],
)
def test_inactive_part_station_and_item_are_rejected(
    override_key: str, override_value: object, expected_column: str
) -> None:
    sheet, row = _continuous_row()
    result = validate_row(sheet, row, _master(**{override_key: override_value}))

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == (expected_column, E_REF_NOT_FOUND)


def test_material_lot_is_rejected_for_measurements() -> None:
    sheet, row = _continuous_row(lot_no="ABF-3619")
    result = validate_row(sheet, row, _master())

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == ("LOT_NO", E_LOT_FORMAT)


@pytest.mark.parametrize(
    ("value", "expected_code"),
    [
        ("1.5", E_NOT_NUMERIC),
        ("0.1", E_NOT_NUMERIC),
        ("-1", E_OUT_OF_PHYSICAL_RANGE),
    ],
)
def test_count_item_rejects_fractional_and_negative_values(value: str, expected_code: str) -> None:
    fields = ("lot_no", "panel", "machine_code", "item_code", "value", "time")
    sheet = _template_sheet(fields, source_type=SRC_MACHINE)
    row = CsvRow(2, ("L261102A001", "1", "AOI-01", "DEFECT_CNT", value, "1793598997"))
    result = validate_row(sheet, row, _master())

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == ("VALUE", expected_code)


def test_count_item_accepts_integer_and_sets_point_to_none() -> None:
    fields = ("lot_no", "panel", "machine_code", "item_code", "value", "time")
    sheet = _template_sheet(fields, source_type=SRC_MACHINE)
    row = CsvRow(2, ("L261102A001", "1", "AOI-01", "DEFECT_CNT", "2", "1793598997"))
    result = validate_row(sheet, row, _master())

    assert isinstance(result, list) and len(result) == 1
    assert result[0].point is None
    assert result[0].value == 2.0
    assert result[0].operator == "OP-0002"


def test_continuous_item_without_point_column_is_rejected() -> None:
    fields = ("lot_no", "panel", "machine_code", "item_code", "value", "time", "operator")
    sheet = _template_sheet(fields)
    row = CsvRow(
        2, ("L261102A001", "1", "LIN-01", "CORE_LW", "50", "2026-11-02 08:30:00", "OP-0001")
    )
    result = validate_row(sheet, row, _master())

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == ("ITEM_CODE", E_REQUIRED_MISSING)


def test_station_wide_sheet_extracts_multiple_points_by_item_name() -> None:
    fields = (
        "lot_no",
        "panel",
        "machine_code",
        "item_code",
        "unit",
        "time",
        "operator",
        "P1",
        "P2",
    )
    sheet = _template_sheet(fields, source_type=SRC_STATION, points=("P1", "P2"))
    row = ExcelRow(
        5,
        ("L261102A001", 2, "LIN-01", "內層線寬", "μm", "2026/11/02 08:30", "OP-0001", 49.5, 50.5),
    )
    result = validate_row(sheet, row, _master())

    assert isinstance(result, list) and len(result) == 2
    assert [(m.panel, m.point, m.value, m.value_column) for m in result] == [
        (2, 1, 49.5, "P1"),
        (2, 2, 50.5, "P2"),
    ]


@pytest.mark.parametrize(
    ("overrides", "expected_column", "expected_code"),
    [
        ({"value": ""}, "VALUE", E_REQUIRED_MISSING),
        ({"lot_no": "BADLOT"}, "LOT_NO", E_LOT_FORMAT),
        ({"panel": "0"}, "PANEL", E_NOT_NUMERIC),
        ({"point": "-2"}, "POINT", E_NOT_NUMERIC),
        ({"value": "NaN"}, "VALUE", E_NOT_NUMERIC),
        ({"value": "1e309"}, "VALUE", E_NOT_NUMERIC),
        ({"value": "-0.001"}, "VALUE", E_OUT_OF_PHYSICAL_RANGE),
        ({"unit": "mm"}, "UNIT", E_UNIT_UNKNOWN),
        ({"operator": "BADOP"}, "OPERATOR", E_OPERATOR_FORMAT),
        ({"operator": "OP-9999"}, "OPERATOR", E_REF_NOT_FOUND),
        ({"time": "not-a-time"}, "TIME", E_DATE_INVALID),
    ],
)
def test_validation_error_codes_and_coordinates(
    overrides: dict[str, object], expected_column: str, expected_code: str
) -> None:
    sheet, row = _continuous_row(**overrides)
    result = validate_row(sheet, row, _master())

    assert isinstance(result, ImportIssue)
    assert (result.row_no, result.column, result.code) == (2, expected_column, expected_code)


@pytest.mark.parametrize(
    ("date_format", "raw_time", "expected"),
    [
        ("dmy", "02/11/2026 08:30:00", datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        ("mdy", "11/02/2026 08:30:00", datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        ("epoch", "1793579400", datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
    ],
)
def test_template_explicit_date_formats(
    date_format: str, raw_time: str, expected: datetime
) -> None:
    fields = ("lot_no", "panel", "point", "machine_code", "item_code", "value", "time", "operator")
    sheet = _template_sheet(fields, date_format=date_format)
    row = CsvRow(2, ("L261102A001", "1", "1", "LIN-01", "CORE_LW", "50", raw_time, "OP-0001"))
    result = validate_row(sheet, row, _master())

    assert isinstance(result, list) and result[0].measured_at == expected


def test_template_epoch_rejects_non_epoch_date_string() -> None:
    fields = ("lot_no", "panel", "point", "machine_code", "item_code", "value", "time", "operator")
    sheet = _template_sheet(fields, date_format="epoch")
    row = CsvRow(
        2, ("L261102A001", "1", "1", "LIN-01", "CORE_LW", "50", "2026-11-02 08:30:00", "OP-0001")
    )
    result = validate_row(sheet, row, _master())

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == ("TIME", E_DATE_INVALID)


def test_legacy_c40_combines_roc_date_and_clock_time() -> None:
    fields = (
        "lot_no",
        "panel",
        "point",
        "machine_code",
        "item_code",
        "value",
        "unit",
        "date",
        "time",
        "operator",
    )
    sheet = _template_sheet(fields, source_type=SRC_LEGACY)
    row = CsvRow(
        2,
        ("L261102A001", "1", "1", "LIN-01", "CORE_LW", "50", "um", "1151102", "083000", "OP-0001"),
    )
    result = validate_row(sheet, row, _master())

    assert isinstance(result, list) and result[0].measured_at == MEASURED_AT


def test_manual_source_falls_back_to_lot_move_operator_and_rejects_missing_move() -> None:
    fields = ("lot_no", "panel", "point", "machine_code", "item_code", "value", "unit", "time")
    sheet = _template_sheet(fields, source_type=SRC_MANUAL)
    row = ExcelRow(2, ("L261102A001", 1, 1, "LIN-01", "內層線寬", 50.0, "μm", "2026/11/02 08:30"))

    ok = validate_row(sheet, row, _master())
    assert isinstance(ok, list) and ok[0].operator == "OP-0001"

    missing = validate_row(sheet, row, _master(moves={}))
    assert isinstance(missing, ImportIssue)
    assert (missing.column, missing.code) == ("LOT_NO", E_REF_NOT_FOUND)


def test_inactive_or_unregistered_operator_is_rejected_even_if_present_in_lot_move() -> None:
    # Confirms the station_operator fallback is gone: only active master operators pass.
    sheet, row = _continuous_row(operator="OP-0001")
    result = validate_row(sheet, row, _master(active_operators={"OP-0002"}))

    assert isinstance(result, ImportIssue)
    assert (result.column, result.code) == ("OPERATOR", E_REF_NOT_FOUND)

    fields = ("lot_no", "panel", "point", "machine_code", "item_code", "value", "unit", "time")
    manual_sheet = _template_sheet(fields, source_type=SRC_MANUAL)
    manual_row = ExcelRow(
        2, ("L261102A001", 1, 1, "LIN-01", "內層線寬", 50.0, "μm", "2026/11/02 08:30")
    )
    manual_result = validate_row(manual_sheet, manual_row, _master(active_operators={"OP-0002"}))
    assert isinstance(manual_result, ImportIssue)
    assert (manual_result.column, manual_result.code) == ("LOT_NO", E_REF_NOT_FOUND)
