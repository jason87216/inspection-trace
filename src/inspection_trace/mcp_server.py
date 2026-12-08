"""Local stdio MCP server for Inspection Trace."""

from collections.abc import Callable
from typing import Annotated

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import AwareDatetime, Field
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from inspection_trace.db import get_engine
from inspection_trace.models import AuditLog, InspectionItem, QTimeRule, Station
from inspection_trace.services import anomalies, compare, imports, lots, records, spc
from inspection_trace.services.errors import QueryError
from inspection_trace.trace.lineage import TraceDirection

server = MCPServer("Inspection Trace")
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)
STATEMENT_TIMEOUT = "5s"
type Code = Annotated[str, Field(min_length=1, max_length=30, pattern=r"^[a-zA-Z0-9_-]+$")]
type Limit = Annotated[int, Field(ge=1, le=100)]


def _open_session() -> Session:
    return Session(get_engine())


def _audit(action: str, target: str, status: str) -> None:
    try:
        with _open_session() as session, session.begin():
            session.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": STATEMENT_TIMEOUT},
            )
            session.add(
                AuditLog(
                    actor="local-stdio",
                    channel="mcp",
                    action=action,
                    target=target,
                    detail={"status": status},
                )
            )
    except SQLAlchemyError as exc:
        raise ToolError("無法保存 MCP 稽核紀錄") from exc


def _query[T](action: str, target: str, read: Callable[[Session], T]) -> T:
    try:
        with _open_session() as session, session.begin():
            session.execute(text("SET TRANSACTION READ ONLY"))
            session.execute(
                text("SELECT set_config('statement_timeout', :timeout, true)"),
                {"timeout": STATEMENT_TIMEOUT},
            )
            result = read(session)
    except QueryError as exc:
        _audit(action, target, "rejected")
        raise ToolError(exc.detail) from exc
    except (SQLAlchemyError, ValueError) as exc:
        _audit(action, target, "failed")
        raise ToolError("查詢無法完成，請確認資料庫與查詢條件") from exc
    _audit(action, target, "ok")
    return result


@server.tool(annotations=READ_ONLY)
def get_lot_anomaly_summary(lot_no: Code, cutoff: AwareDatetime | None = None) -> dict[str, object]:
    """Get lot and upstream split evidence, coverage, Q-time, bounded SPC signals,
    and follow_up_queries when signals are truncated.
    """
    return _query(
        "get_lot_anomaly_summary",
        lot_no,
        lambda session: anomalies.lot_anomaly_summary(session, lot_no, cutoff),
    )


@server.tool(annotations=READ_ONLY)
def trace_lot(
    lot_no: Code,
    direction: TraceDirection = "up",
    max_depth: Annotated[int, Field(ge=1, le=10)] = 10,
    limit: Limit = 50,
) -> dict[str, object]:
    """Trace material or downstream lots; parent/child codes are evidence."""
    result = _query(
        "trace_lot", lot_no, lambda session: lots.lot_trace(lot_no, session, direction, max_depth)
    )
    data = result.model_copy(update={"links": result.links[:limit]}).model_dump(mode="json")
    return {**data, "total": len(result.links)}


@server.tool(annotations=READ_ONLY)
def get_lot_history(lot_no: Code, limit: Limit = 50) -> dict[str, object]:
    """Get a batch's station movements and Q-time evidence, including inherited source lots."""
    result = _query("get_lot_history", lot_no, lambda session: lots.lot_detail(lot_no, session))
    data = result.model_copy(
        update={"movements": result.movements[:limit], "qtime": result.qtime[:limit]}
    ).model_dump(mode="json")
    return {**data, "movement_count": len(result.movements), "qtime_count": len(result.qtime)}


@server.tool(annotations=READ_ONLY)
def check_qtime(
    start: AwareDatetime, end: AwareDatetime, over_only: bool = True, limit: Limit = 50
) -> dict[str, object]:
    """Get waiting times in a timezone-aware period up to 31 days."""
    result = _query(
        "check_qtime",
        "period",
        lambda session: lots.period_qtime(session, start, end, over_only, limit=limit + 1),
    )
    data = result.model_copy(update={"items": result.items[:limit]}).model_dump(mode="json")
    return {**data, "truncated": len(result.items) > limit}


@server.tool(annotations=READ_ONLY)
def query_records(
    lot_no: Code | None = None,
    item_code: Code | None = None,
    station_code: Code | None = None,
    machine_code: Code | None = None,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    out_of_spec: bool = False,
    page: Annotated[int, Field(ge=1, le=10_000)] = 1,
    page_size: Limit = 20,
) -> records.RecordPage:
    """Find measurements by at least one filter; filter out_of_spec=true retrieves
    OUT_OF_SPEC violations with record, file, and row evidence.
    """
    return _query(
        "query_records",
        lot_no or item_code or machine_code or station_code or "period",
        lambda session: records.records(
            session,
            lot_no,
            station_code,
            machine_code,
            item_code,
            start,
            end,
            out_of_spec,
            page,
            page_size,
        ),
    )


@server.tool(annotations=READ_ONLY)
def spc_status(
    item_code: Code,
    machine: Code,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    baseline_points: Annotated[int, Field(ge=5, le=200)] = 20,
    limit: Limit = 25,
    lot_no: Code | None = None,
) -> dict[str, object]:
    """Summarize I-MR limits and return only measurements that triggered a signal;
    use with follow_up_queries when summary signals are truncated.
    """
    result = _query(
        "spc_status",
        f"{item_code}/{machine}",
        lambda session: spc.chart(session, item_code, machine, start, end, baseline_points),
    )
    signals = [
        point
        for point in result.points
        if point.signals and (lot_no is None or point.lot_no == lot_no)
    ]
    return {
        **result.model_dump(mode="json", exclude={"points"}),
        "observation_count": len(result.points),
        "signal_count": len(signals),
        "signals": [point.model_dump(mode="json") for point in signals[:limit]],
    }


@server.tool(annotations=READ_ONLY)
def compare_groups(
    item_code: Code, start: AwareDatetime, end: AwareDatetime, group_by: compare.GroupBy
) -> list[compare.GroupSummary]:
    """Compare means and out-of-spec rates by machine, raw material lot, or Taipei shift."""
    return _query(
        "compare_groups",
        item_code,
        lambda session: compare.compare_groups(session, item_code, start, end, group_by),
    )


@server.tool(annotations=READ_ONLY)
def get_import_errors(
    batch_id: Annotated[int, Field(ge=1, le=2**31 - 1)], limit: Limit = 50
) -> dict[str, object]:
    """Read error codes and original row/column evidence for an upload attempt."""
    result = _query(
        "get_import_errors", str(batch_id), lambda session: imports.get_import(batch_id, session)
    )
    return {
        "batch_id": result.id,
        "file_name": result.file_name,
        "status": result.status,
        "duplicate_of_id": result.duplicate_of_id,
        "total": result.error_count,
        "errors": [error.model_dump(exclude={"raw_value"}) for error in result.errors[:limit]],
    }


@server.resource("inspection://stations", mime_type="application/json")
def stations() -> list[dict[str, object]]:
    """Process stations in route order."""
    statement = select(Station.code, Station.name, Station.seq, Station.active)
    return _query(
        "read_stations",
        "stations",
        lambda session: [
            dict(row)
            for row in session.execute(statement.order_by(Station.seq).limit(100)).mappings()
        ],
    )


@server.resource("inspection://items", mime_type="application/json")
def items() -> list[dict[str, object]]:
    """Inspection items, units, and specification limits."""
    item = InspectionItem
    statement = select(item.code, item.name, item.station_code, item.unit, item.lsl, item.usl)
    return _query(
        "read_items",
        "items",
        lambda session: [
            dict(row)
            for row in session.execute(statement.order_by(item.code).limit(100)).mappings()
        ],
    )


@server.resource("inspection://qtime-rules", mime_type="application/json")
def qtime_rules() -> list[dict[str, object]]:
    """Configured waits between process stations."""
    rule = QTimeRule
    statement = select(rule.from_station_code, rule.to_station_code, rule.limit_hours)
    return _query(
        "read_qtime_rules",
        "qtime-rules",
        lambda session: [
            dict(row) for row in session.execute(statement.order_by(rule.id).limit(100)).mappings()
        ],
    )


@server.prompt()
def investigate_anomaly(subject: Code) -> str:
    """Retrieve and summarize recorded anomalies for an inspection lot."""
    return (
        f"Retrieve get_lot_anomaly_summary for lot {subject} at the requested cutoff. "
        "Report the returned coverage value directly (complete, partial, or missing_measurements). "
        "List related SPC signals with source lot, item, machine, record ID, time and value. "
        "List over-limit Q-times as signal=QTIME_OVER with station pair, source lots, "
        "timestamps, hours and limit. "
        "Use query_records with filter out_of_spec=true for specification violations at the "
        "cutoff and report each as signal=OUT_OF_SPEC. "
        "If follow_up_queries is non-empty, call each listed spc_status query using its exact "
        "arguments. "
        "Keep historical comparisons separate."
    )


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
