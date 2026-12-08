from datetime import UTC, datetime, timedelta

from inspection_trace.services.anomalies import _summary_coverage, summarize_chart
from inspection_trace.services.spc import ChartView, Observation
from inspection_trace.spc.chart import build_chart


def test_quiet_history_requires_independent_baseline() -> None:
    values = [10.0] * 25
    result = build_chart(values, 20)
    chart = ChartView(
        item_code="metric",
        machine_code="equipment",
        unit="mm",
        baseline_points=20,
        individual_limits=result.individual_limits,
        range_limits=result.range_limits,
        points=[
            Observation(
                id=i + 1,
                lot_no="history" if i < 20 else "target",
                measured_at=datetime(2026, 1, 1, tzinfo=UTC) + timedelta(seconds=i),
                value=v,
                moving_range=p.moving_range,
                signals=p.signals,
            )
            for i, (p, v) in enumerate(zip(result.points, values, strict=True))
        ],
    )
    summary = summarize_chart(chart, {"target"}, "target")
    assert (summary["status"], summary["monitored_related_count"], summary["signals"]) == (
        "checked",
        5,
        [],
    )
    assert (
        summarize_chart(chart, {"target", "history"}, "target")["status"] == "insufficient_baseline"
    )


def test_summary_coverage_classification() -> None:
    ok_qtime = [{"status": "within_limit"}]
    assert (
        _summary_coverage(
            "missing_measurements",
            [],
            ok_qtime,
            links_truncated=False,
            series_truncated=False,
            qtime_truncated=False,
        )
        == "missing_measurements"
    )
    assert (
        _summary_coverage(
            "present",
            [{"status": "checked"}, {"status": "not_continuous"}],
            ok_qtime,
            links_truncated=False,
            series_truncated=False,
            qtime_truncated=False,
        )
        == "complete"
    )
    assert (
        _summary_coverage(
            "present",
            [{"status": "checked"}, {"status": "insufficient_baseline"}],
            ok_qtime,
            links_truncated=False,
            series_truncated=False,
            qtime_truncated=False,
        )
        == "partial"
    )
    assert (
        _summary_coverage(
            "present",
            [{"status": "not_continuous"}],
            ok_qtime,
            links_truncated=False,
            series_truncated=False,
            qtime_truncated=False,
        )
        == "partial"
    )
    assert (
        _summary_coverage(
            "present",
            [{"status": "signals"}],
            [{"status": "in_progress"}],
            links_truncated=False,
            series_truncated=False,
            qtime_truncated=False,
        )
        == "partial"
    )
    assert (
        _summary_coverage(
            "present",
            [{"status": "checked"}],
            ok_qtime,
            links_truncated=False,
            series_truncated=True,
            qtime_truncated=False,
        )
        == "partial"
    )
