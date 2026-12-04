"""Unit tests for pure normalization functions (numbers, units, dates, rounding)."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

import pytest

from inspection_trace.ingestion.normalization import (
    TAIPEI,
    clean_text,
    normalize_value,
    parse_clock,
    parse_number,
    parse_positive_int,
    parse_roc_day,
    parse_timestamp,
    unit_multiplier,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, ""),
        ("  Ｌ２６１１０２Ａ００１　", "L261102A001"),
        ("５０．２５", "50.25"),
        (123, "123"),
    ],
)
def test_clean_text_normalizes_fullwidth_and_whitespace(raw: object, expected: str) -> None:
    assert clean_text(raw) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0", Decimal("0")),
        ("-12.345", Decimal("-12.345")),
        ("+3.5", Decimal("3.5")),
        (".5", Decimal("0.5")),
        ("5.", Decimal("5")),
        ("1.25e2", Decimal("125")),
        ("1E-3", Decimal("0.001")),
    ],
)
def test_parse_number_accepts_finite_decimal_strings(text: str, expected: Decimal) -> None:
    assert parse_number(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "49,8",
        "NaN",
        "nan",
        "inf",
        "-inf",
        "Infinity",
        "1e400",
        "-1e400",
        "abc",
        "12.3.4",
    ],
)
def test_parse_number_rejects_non_finite_and_invalid_strings(text: str) -> None:
    with pytest.raises(ValueError):
        parse_number(text)


@pytest.mark.parametrize(("text", "expected"), [("1", 1), ("2147483647", 2147483647)])
def test_parse_positive_int_accepts_32bit_positive_bounds(text: str, expected: int) -> None:
    assert parse_positive_int(text) == expected


@pytest.mark.parametrize("text", ["0", "-1", "1.0", "2147483648", "abc", ""])
def test_parse_positive_int_rejects_out_of_range_and_non_digits(text: str) -> None:
    with pytest.raises(ValueError):
        parse_positive_int(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1151102", date(2026, 11, 2)),
        ("0590101", date(1970, 1, 1)),
    ],
)
def test_parse_roc_day_converts_seven_digit_roc_dates(text: str, expected: date) -> None:
    assert parse_roc_day(text) == expected


@pytest.mark.parametrize("text", ["20261102", "1151301", "1150230", "115-11-02"])
def test_parse_roc_day_rejects_invalid_dates(text: str) -> None:
    with pytest.raises(ValueError):
        parse_roc_day(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("000000", time(0, 0, 0)),
        ("235959", time(23, 59, 59)),
    ],
)
def test_parse_clock_parses_hhmmss(text: str, expected: time) -> None:
    assert parse_clock(text) == expected


@pytest.mark.parametrize("text", ["240000", "126000", "1234", "12:34:56"])
def test_parse_clock_rejects_invalid_times(text: str) -> None:
    with pytest.raises(ValueError):
        parse_clock(text)


@pytest.mark.parametrize(
    ("raw", "machine", "expected"),
    [
        # Excel serial number: 2026-11-02 08:30:00 -> 46328 + 8.5/24
        (46328 + 8.5 / 24, False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        # Already a naive datetime from openpyxl
        (datetime(2026, 11, 2, 9, 15, 0), False, datetime(2026, 11, 2, 9, 15, tzinfo=TAIPEI)),
        # Aware UTC datetime converted to Taipei (+08:00)
        (
            datetime(2026, 11, 2, 1, 15, tzinfo=UTC),
            False,
            datetime(2026, 11, 2, 9, 15, tzinfo=TAIPEI),
        ),
        # ISO with space and ISO with T
        ("2026-11-02 08:30:00", False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        ("2026-11-02T08:30:00+08:00", False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        # Slash formats with and without seconds
        ("2026/11/02 08:30", False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        ("2026/11/02 08:30:45", False, datetime(2026, 11, 2, 8, 30, 45, tzinfo=TAIPEI)),
        # Compact formats
        ("20261102 0830", False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        ("20261102083045", False, datetime(2026, 11, 2, 8, 30, 45, tzinfo=TAIPEI)),
        # ROC year with slash
        ("115/11/02 08:30:00", False, datetime(2026, 11, 2, 8, 30, tzinfo=TAIPEI)),
        # Machine Unix epoch seconds (including 9-digit early epoch)
        (
            "1793598997",
            True,
            (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=1793598997)).astimezone(TAIPEI),
        ),
        ("000000000", True, datetime(1970, 1, 1, 8, 0, tzinfo=TAIPEI)),
    ],
)
def test_parse_timestamp_handles_supported_formats(
    raw: object, machine: bool, expected: datetime
) -> None:
    assert parse_timestamp(raw, machine=machine) == expected  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("raw", "machine"),
    [
        # Excel serial bounds and boolean rejection
        (0, False),
        (-5.5, False),
        (2_958_466, False),
        (True, False),
        # Machine sources reject Excel numeric serials (must be epoch text or datetime string)
        (46328.5, True),
        # Date-only string without time
        ("2026-11-02", False),
        # Unrecognized strings and short epoch
        ("not-a-date", False),
        ("12345678", True),
        ("", False),
    ],
)
def test_parse_timestamp_rejects_invalid_inputs(raw: object, machine: bool) -> None:
    with pytest.raises(ValueError):
        parse_timestamp(raw, machine=machine)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("source", "target", "expected"),
    [
        ("μm", "μm", Decimal(1)),
        ("um", "μm", Decimal(1)),
        ("UM", "μm", Decimal(1)),
        ("微米", "μm", Decimal(1)),
        ("mil", "μm", Decimal("25.4")),
        ("MIL", "μm", Decimal("25.4")),
        ("PCS", "pcs", Decimal(1)),
    ],
)
def test_unit_multiplier_resolves_aliases_and_case(
    source: str, target: str, expected: Decimal
) -> None:
    assert unit_multiplier(source, target) == expected


@pytest.mark.parametrize(("source", "target"), [("mm", "μm"), ("mil", "pcs"), ("unknown", "μm")])
def test_unit_multiplier_rejects_incompatible_units(source: str, target: str) -> None:
    with pytest.raises(ValueError):
        unit_multiplier(source, target)


@pytest.mark.parametrize(
    ("number", "multiplier", "expected"),
    [
        # ROUND_HALF_UP (not banker's rounding: 1.0025 -> 1.003, not 1.002)
        (Decimal("1.0025"), Decimal(1), 1.003),
        (Decimal("1.0015"), Decimal(1), 1.002),
        (Decimal("1.0024"), Decimal(1), 1.002),
        # Negative half-up rounds away from zero
        (Decimal("-1.0025"), Decimal(1), -1.003),
        # Unit conversion (mil -> μm) rounded to 3 decimal places
        (Decimal("1.9685"), Decimal("25.4"), 50.0),
    ],
)
def test_normalize_value_uses_round_half_up_to_three_decimals(
    number: Decimal, multiplier: Decimal, expected: float
) -> None:
    assert normalize_value(number, multiplier) == expected


def test_normalize_value_rejects_overflow_beyond_float_range() -> None:
    with pytest.raises(ValueError):
        normalize_value(Decimal("1e309"), Decimal(1))
