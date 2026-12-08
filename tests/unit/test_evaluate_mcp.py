from scripts.evaluate_mcp import score, spc_rows


def test_score_deduplicates_and_checks_actual_tool_evidence() -> None:
    chart = {
        "item_code": "I",
        "machine_code": "M",
        "signals": [
            {
                "lot_no": "L",
                "id": 7,
                "value": 12.5,
                "measured_at": "2026-11-09T00:00:00Z",
                "signals": ["I_OUTSIDE_3SIGMA", "MR_OUTSIDE_LIMIT"],
            }
        ],
    }
    rows = spc_rows(chart)
    snapshot = {
        "lot_no": "L",
        "cutoff": "2026-11-10T00:00:00Z",
        "coverage": "complete",
        "anomalies": rows,
    }
    calls = [
        {"tool": "spc_status", "is_error": True},
        {
            "tool": "get_lot_anomaly_summary",
            "is_error": False,
            "result": {"lot_no": "L", "cutoff": snapshot["cutoff"], "qtime": [], "series": [chart]},
        },
    ]
    answer = {"coverage": "complete", "anomalies": [rows[0], rows[0], {**rows[1], "record_id": 99}]}
    result = score(snapshot, answer, calls)
    assert (result["precision"], result["recall"]) == (0.5, 0.5)
    assert result["data_accuracy"] == 8 / 15
    assert (result["tool_calls"], result["failed_calls"]) == (2, 1)
    assert score(snapshot, answer, [])["recall"] == 0
    assert (
        score(snapshot, {"coverage": "complete", "anomalies": [{**rows[0], "value": 0}]}, calls)[
            "data_accuracy"
        ]
        == 7 / 8
    )


def test_no_signals_does_not_imply_complete_coverage() -> None:
    snapshot = {
        "lot_no": "L",
        "cutoff": "2026-11-10T00:00:00Z",
        "coverage": "missing_measurements",
        "anomalies": [],
    }
    calls = [
        {
            "tool": "get_lot_anomaly_summary",
            "is_error": False,
            "result": {**snapshot, "series": [], "qtime": []},
        }
    ]
    answer = {"coverage": "complete", "anomalies": []}
    result = score(snapshot, answer, calls)
    assert result["precision"] is None and result["recall"] is None
    assert result["data_accuracy"] == 0
    answer["coverage"] = "missing_measurements"
    assert score(snapshot, answer, calls)["data_accuracy"] == 1
