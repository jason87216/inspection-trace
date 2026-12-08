"""Bounded lot-centred evidence over active measurements and static upstream links."""

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from time import monotonic

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from inspection_trace.models import InspectionItem, active_inspection_record
from inspection_trace.services import lots, spc
from inspection_trace.services.errors import QueryError, require_aware_times

MAX_SERIES = 12
MAX_SIGNALS = 5
BASELINE = 20
FOLLOW_UP_SIGNAL_LIMIT = 100


def _signal_hits(
    chart: spc.ChartView, related: set[str], lot_no: str
) -> tuple[int, list[spc.Observation], list[spc.Observation]]:
    monitored = chart.points[chart.baseline_points :]
    eligible = [point for point in monitored if point.lot_no in related]
    first = next((p.measured_at for p in chart.points if p.lot_no in related), None)
    prior = sum(p.measured_at < first for p in chart.points) if first else 0
    if prior < chart.baseline_points:
        eligible = []
    hits = [point for point in eligible if point.signals]
    hits.sort(key=lambda point: point.lot_no != lot_no)
    return prior, eligible, hits


def _summary_coverage(
    measurement_status: str,
    series: list[dict[str, object]],
    qtime: list[dict[str, object]],
    *,
    links_truncated: bool,
    series_truncated: bool,
    qtime_truncated: bool,
) -> str:
    if measurement_status == "missing_measurements":
        return "missing_measurements"
    statuses = [str(s["status"]) for s in series]
    if (
        links_truncated
        or series_truncated
        or qtime_truncated
        or not any(s in {"checked", "signals"} for s in statuses)
        or any(s not in {"checked", "signals", "not_continuous"} for s in statuses)
        or any(w["status"] not in {"within_limit", "over_limit"} for w in qtime)
    ):
        return "partial"
    return "complete"


def summarize_chart(chart: spc.ChartView, related: set[str], lot_no: str) -> dict:
    monitored = chart.points[chart.baseline_points :]
    prior, eligible, hits = _signal_hits(chart, related, lot_no)
    first = next((p.measured_at for p in chart.points if p.lot_no in related), None)
    selected = {point.id for point in hits[:MAX_SIGNALS]}
    neighbors = [previous for previous, current in pairwise(chart.points) if current.id in selected]
    # Keep historical comparisons outside the related-lot signal count.
    rules = {rule for point in hits for rule in point.signals}
    references = []
    for point in reversed(monitored):
        if not rules:
            break
        if first and point.measured_at < first and rules.intersection(point.signals):
            references.append(point.model_dump(mode="json"))
            rules.difference_update(point.signals)
    return {
        "historical_signals": references,
        "previous_points": [point.model_dump(mode="json") for point in neighbors],
        **chart.model_dump(mode="json", exclude={"points"}),
        "prior_observation_count": prior,
        "observation_count": len(chart.points),
        "monitored_related_count": len(eligible),
        "status": "signals" if hits else "checked" if eligible else "insufficient_baseline",
        "signal_count": len(hits),
        "signals": [p.model_dump(mode="json") for p in hits[:MAX_SIGNALS]],
        "signals_truncated": len(hits) > MAX_SIGNALS,
    }


def lot_anomaly_summary(session: Session, lot_no: str, cutoff: datetime | None = None) -> dict:
    cutoff = cutoff or datetime.now(UTC)
    require_aware_times(cutoff)
    deadline = monotonic() + 6
    lot = lots.lot_detail(lot_no, session, cutoff)
    trace = lots.lot_trace(lot_no, session, "up", max_depth=lots.SPLIT_DEPTH_LIMIT)
    related = {lot_no}
    for edge in trace.links:
        if edge.relation == "split" and edge.child_lot_no in related:
            related.add(edge.parent_lot_no)

    r = active_inspection_record.c
    keys = (r.item_code, r.machine_code, InspectionItem.kind)
    groups = session.execute(
        select(
            *keys,
            func.count(),
            func.count().filter(r.lot_no == lot_no),
            func.min(r.measured_at),
            func.max(r.measured_at),
        )
        .join(InspectionItem, InspectionItem.code == r.item_code)
        .where(r.lot_no.in_(related), r.measured_at <= cutoff)
        .group_by(*keys)
        .order_by(func.bool_or(r.lot_no == lot_no).desc(), *keys)
        .limit(MAX_SERIES + 1)
    ).all()
    series = []
    follow_up_queries: list[dict[str, object]] = []
    for item, machine, kind, count, target_count, first, last in groups[:MAX_SERIES]:
        start = first - timedelta(days=31)
        data = dict(
            item_code=item,
            machine_code=machine,
            related_count=count,
            target_count=target_count,
            start=start.isoformat(),
            end=last.isoformat(),
            baseline_points=BASELINE,
        )
        series.append(data)
        if kind != "continuous":
            data["status"] = "not_continuous"
        elif monotonic() >= deadline:
            data["status"] = "time_budget_exceeded"
        else:
            try:
                with session.begin_nested():
                    chart = spc.chart(session, item, machine, start, last, BASELINE)
                data.update(summarize_chart(chart, related, lot_no))
                if data.get("signals_truncated"):
                    _, _, hits = _signal_hits(chart, related, lot_no)
                    truncated_lots = sorted(
                        {point.lot_no for point in hits[MAX_SIGNALS:]},
                        key=lambda code: (code != lot_no, code),
                    )
                    for source_lot in truncated_lots:
                        follow_up_queries.append(
                            {
                                "tool": "spc_status",
                                "reason": "signals_truncated",
                                "arguments": {
                                    "item_code": item,
                                    "machine": machine,
                                    "lot_no": source_lot,
                                    "start": start.isoformat(),
                                    "end": last.isoformat(),
                                    "baseline_points": BASELINE,
                                    "limit": FOLLOW_UP_SIGNAL_LIMIT,
                                },
                            }
                        )
            except spc.ChartLimitError:
                data["status"] = "chart_limit_exceeded"
            except (QueryError, SQLAlchemyError):
                data["status"] = "check_failed"

    qtime_rows = [w.model_dump(mode="json") for w in lot.qtime[:50]]
    links_truncated = len(trace.links) > 50
    movements_truncated = len(lot.movements) > 50
    qtime_truncated = len(lot.qtime) > 50
    series_truncated = len(groups) > MAX_SERIES
    measurement_status = "present" if groups else "missing_measurements"
    coverage = _summary_coverage(
        measurement_status,
        series,
        qtime_rows,
        links_truncated=links_truncated,
        series_truncated=series_truncated,
        qtime_truncated=qtime_truncated,
    )

    return {
        "lot_no": lot_no,
        "cutoff": cutoff.isoformat(),
        "coverage": coverage,
        "follow_up_queries": follow_up_queries,
        "movements": [
            {
                **m.model_dump(mode="json"),
                "elapsed_hours": (m.end_at - m.start_at).total_seconds() / 3600
                if m.end_at
                else None,
            }
            for m in lot.movements[:50]
        ],
        "qtime": qtime_rows,
        "links": [asdict(edge) for edge in trace.links[:50]],
        "upstream_depth_limit": lots.SPLIT_DEPTH_LIMIT,
        "upstream_depth_reached": any(edge.depth == lots.SPLIT_DEPTH_LIMIT for edge in trace.links),
        "links_truncated": links_truncated,
        "movements_truncated": movements_truncated,
        "qtime_truncated": qtime_truncated,
        "measurement_status": measurement_status,
        "series": series,
        "series_truncated": series_truncated,
    }
