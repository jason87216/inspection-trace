from datetime import UTC, datetime, timedelta

from inspection_trace.services.anomalies import summarize_chart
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
