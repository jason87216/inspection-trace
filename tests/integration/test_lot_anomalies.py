"""Exercise the same aggregate and chart path used by the trace UI and MCP."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from inspection_trace.ingestion.loader import import_file
from inspection_trace.models import InspectionRecord, LotLink
from inspection_trace.services import anomalies, spc

pytestmark = pytest.mark.integration


def test_related_series_history_cutoff_and_chart_isolation(
    seeded_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = seeded_session
    sample = Path("samples/files/MES_OLD_C40_1151103.csv")
    batch = import_file(session, sample.name, sample.read_bytes())
    parent, child, other = "L261102A001", "L261102C007", "L261102B002"
    session.add(LotLink(parent_lot_no=parent, child_lot_no=child, relation="split"))
    start = datetime(2026, 10, 1, tzinfo=UTC)
    for item, machine in [("VIA_TOP_D", "LDR-01"), ("VIA_BOT_D", "LDR-02")]:
        for i in range(65):
            session.add(
                InspectionRecord(
                    lot_no=other if i < 55 else parent if i < 60 else child,
                    panel=i + 1,
                    point=1,
                    machine_code=machine,
                    item_code=item,
                    station_code="B20",
                    measured_at=start + timedelta(minutes=i),
                    value=60 if i < 20 else 90,
                    import_batch_id=batch,
                    source_row_no=i + 2,
                    operator="OP-0001",
                )
            )
    session.flush()
    cutoff = start + timedelta(minutes=62)
    summary = anomalies.lot_anomaly_summary(session, child, cutoff)
    assert summary["coverage"] == "complete"
    assert len(summary["series"]) == 2
    for series in summary["series"]:
        assert series["status"] == "signals"
        assert series["observation_count"] == 63
        assert series["related_count"] == series["signal_count"] == 8
        assert series["signals_truncated"]
        assert [p["lot_no"] for p in series["signals"]] == [child] * 3 + [parent] * 2
    assert summary["follow_up_queries"] == [
        {
            "tool": "spc_status",
            "reason": "signals_truncated",
            "arguments": {
                "item_code": series["item_code"],
                "machine": series["machine_code"],
                "lot_no": parent,
                "start": series["start"],
                "end": series["end"],
                "baseline_points": series["baseline_points"],
                "limit": 100,
            },
        }
        for series in summary["series"]
    ]
    limited = anomalies.lot_anomaly_summary(session, other, start + timedelta(minutes=8))
    assert limited["coverage"] == "partial"
    assert limited["follow_up_queries"] == []
    assert all(s["status"] == "insufficient_baseline" for s in limited["series"])
    original = spc.chart

    def fail_one(session: Session, item: str, *args: object) -> spc.ChartView:
        if item == "VIA_BOT_D":
            session.execute(text("SELECT 1/0"))
        return original(session, item, *args)

    monkeypatch.setattr(spc, "chart", fail_one)
    result = anomalies.lot_anomaly_summary(session, child, cutoff)
    assert result["coverage"] == "partial"
    assert [s["status"] for s in result["series"]] == ["check_failed", "signals"]
    monkeypatch.setattr(spc, "MAX_CHART_POINTS", 25)
    capped = anomalies.lot_anomaly_summary(session, child, cutoff)
    assert capped["coverage"] == "partial"
    assert capped["series"][1]["status"] == "chart_limit_exceeded"


def test_summary_http_missing_and_unknown(client: TestClient) -> None:
    result = client.get("/lots/L261102A001/anomalies").json()
    assert result["measurement_status"] == "missing_measurements"
    assert result["coverage"] == "missing_measurements"
    assert result["follow_up_queries"] == []
    assert result["links"] and result["movements"] and result["qtime"]
    assert client.get("/lots/UNKNOWN/anomalies").status_code == 404
