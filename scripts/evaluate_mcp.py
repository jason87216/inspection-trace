"""Freeze observable lot signals or score a client's saved tool-use session offline."""

import argparse
import json
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import or_, select, text
from sqlalchemy.orm import Session

from inspection_trace.db import get_engine
from inspection_trace.models import InspectionItem, active_inspection_record
from inspection_trace.services import anomalies, spc


def spc_rows(series: dict) -> list[dict]:
    return [
        dict(
            lot_no=p["lot_no"],
            item_code=series["item_code"],
            machine_code=series["machine_code"],
            signal=signal,
            record_id=p["id"],
            measured_at=p["measured_at"],
            value=p["value"],
        )
        for p in series.get("signals", [])
        for signal in p["signals"]
    ]


def waits(rows: list[dict]) -> list[dict]:
    fields = (
        "lot_no",
        "from_station_code",
        "to_station_code",
        "from_lot_no",
        "to_lot_no",
        "from_end",
        "to_start",
        "hours",
        "limit_hours",
    )
    return [
        {"signal": "QTIME_OVER", **{k: w[k] for k in fields}}
        for w in rows
        if w["status"] == "over_limit"
    ]


def reference(session: Session, lot_no: str, cutoff: datetime) -> dict:
    data = anomalies.lot_anomaly_summary(session, lot_no, cutoff)
    related = {lot_no}
    for link in data["links"]:
        if link["relation"] == "split" and link["child_lot_no"] in related:
            related.add(link["parent_lot_no"])
    if data["links_truncated"] or data["series_truncated"] or data["qtime_truncated"]:
        raise ValueError("Incomplete reference scope; choose a smaller lot case.")
    rows = waits(data["qtime"])
    r = active_inspection_record.c
    violations = (
        select(
            r.id.label("record_id"), r.lot_no, r.item_code, r.machine_code, r.measured_at, r.value
        )
        .join(InspectionItem, InspectionItem.code == r.item_code)
        .where(
            r.lot_no.in_(related),
            r.measured_at <= cutoff,
            or_(r.value < InspectionItem.lsl, r.value > InspectionItem.usl),
        )
        .order_by(r.id)
    )
    for row in session.execute(violations).mappings():
        rows.append({**row, "signal": "OUT_OF_SPEC", "measured_at": row["measured_at"].isoformat()})
    statuses = []
    for series in data["series"]:
        status = series["status"]
        statuses.append(status)
        if status in {"time_budget_exceeded", "check_failed"}:
            raise ValueError(f"Reference query failed for {lot_no}: {status}")
        if series.get("signals_truncated"):
            chart = spc.chart(
                session,
                series["item_code"],
                series["machine_code"],
                datetime.fromisoformat(series["start"]),
                datetime.fromisoformat(series["end"]),
                series["baseline_points"],
            )
            points = [
                p.model_dump(mode="json") for p in chart.points if p.signals and p.lot_no in related
            ]
            if any(sum(p["lot_no"] == lot for p in points) > 100 for lot in related):
                raise ValueError("Reference exceeds the per-lot spc_status evidence limit.")
            series = {**series, "signals": points}
        rows.extend(spc_rows(series))
    coverage = "complete"
    if data["measurement_status"] == "missing_measurements":
        coverage = "missing_measurements"
    elif (
        not any(s in {"checked", "signals"} for s in statuses)
        or any(s not in {"checked", "signals", "not_continuous"} for s in statuses)
        or any(w["status"] not in {"within_limit", "over_limit"} for w in data["qtime"])
    ):
        coverage = "partial"
    return {"lot_no": lot_no, "cutoff": data["cutoff"], "coverage": coverage, "anomalies": rows}


def key(row: dict) -> tuple:
    if row.get("signal") == "QTIME_OVER":
        return (
            "QTIME_OVER",
            row.get("lot_no"),
            row.get("from_station_code"),
            row.get("to_station_code"),
        )
    return (row.get("signal"), row.get("record_id"))


def normalized(row: dict) -> dict:
    row = row.copy()
    for field in ("measured_at", "from_end", "to_start"):
        if field in row:
            try:
                dt = datetime.fromisoformat(row[field])
                if dt.utcoffset() is not None:
                    row[field] = dt.astimezone(UTC).isoformat()
            except (TypeError, ValueError):
                pass
    return row


def score(expected: dict, answer: dict, calls: list[dict]) -> dict:
    truth = {key(r): normalized(r) for r in expected["anomalies"]}
    seen = defaultdict(list)
    failures = 0
    summary_seen = False
    for call in calls:
        if call["is_error"]:
            failures += 1
            continue
        data = call["result"]
        name = call["tool"]
        rows = []
        if name == "get_lot_anomaly_summary":
            same_cutoff = normalized({"measured_at": data["cutoff"]}) == normalized(
                {"measured_at": expected["cutoff"]}
            )
            if data["lot_no"] != expected["lot_no"] or not same_cutoff:
                continue
            summary_seen = True
            rows = waits(data["qtime"])
            for series in data["series"]:
                rows.extend(spc_rows(series))
        elif name == "spc_status":
            rows = spc_rows(data)
        elif name == "query_records":
            rows = [
                {
                    **{
                        k: r[k]
                        for k in ("lot_no", "item_code", "machine_code", "measured_at", "value")
                    },
                    "record_id": r["id"],
                    "signal": "OUT_OF_SPEC",
                }
                for r in data["items"]
                if r["out_of_spec"]
            ]
        elif name in {"get_lot_history", "check_qtime"}:
            rows = waits(data["qtime" if name == "get_lot_history" else "items"])
        for r in rows:
            seen[key(r)].append(normalized(r))

    reported = defaultdict(list)
    for r in answer["anomalies"]:
        reported[key(r)].append(normalized(r))
    correct = set()
    fields_correct = int(summary_seen and answer.get("coverage") == expected["coverage"])
    fields_total = 1
    for unit, variants in reported.items():
        actual = truth.get(unit)
        fields = set(actual or variants[0]).union(*(r.keys() for r in variants))
        fields_total += len(fields)
        if actual is None:
            continue
        matching_fields = {
            field
            for field in fields
            if field in actual
            and all(
                field in r
                and r[field] == actual[field]
                and isinstance(r[field], bool) == isinstance(actual[field], bool)
                for r in variants
            )
        }
        fields_correct += len(matching_fields)
        identity = (
            {"lot_no", "signal", "from_station_code", "to_station_code", "from_lot_no", "to_lot_no"}
            if actual["signal"] == "QTIME_OVER"
            else {"lot_no", "item_code", "machine_code", "signal", "record_id"}
        )
        if identity <= matching_fields and actual in seen[unit]:
            correct.add(unit)
    return {
        "precision": len(correct) / len(reported) if reported else None,
        "recall": len(correct) / len(truth) if truth else None,
        "data_accuracy": fields_correct / fields_total,
        "tool_calls": len(calls),
        "failed_calls": failures,
        "missing_or_incorrect": [r for unit, r in truth.items() if unit not in correct],
        "incorrect_or_unverified": [
            variants[0] for unit, variants in reported.items() if unit not in correct
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    freeze = modes.add_parser("reference")
    freeze.add_argument("lot_no")
    freeze.add_argument("cutoff", type=datetime.fromisoformat)
    freeze.add_argument("output", type=Path)
    compare = modes.add_parser("score")
    for name in ("reference", "answer", "calls"):
        compare.add_argument(name, type=Path)
    args = parser.parse_args()
    if args.mode == "reference":
        with Session(get_engine()) as session, session.begin():
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            session.execute(text("SET LOCAL statement_timeout='5s'"))
            result = reference(session, args.lot_no, args.cutoff)
        with args.output.open("x", encoding="utf8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    else:
        result = score(
            *(json.loads(p.read_bytes()) for p in (args.reference, args.answer, args.calls))
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
