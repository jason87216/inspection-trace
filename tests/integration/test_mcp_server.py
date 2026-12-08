"""Integration tests for the local MCP server against a real isolated PostgreSQL schema.

Unlike savepoint-wrapped tests, these tests use a dedicated throwaway schema with real
committed transactions so PostgreSQL's `SET TRANSACTION READ ONLY`, `statement_timeout`,
and the separate audit-log transaction behave exactly as in production.
"""

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from inspection_trace import mcp_server
from inspection_trace.config import get_settings
from inspection_trace.db import Base, get_engine
from inspection_trace.ingestion.loader import import_file
from inspection_trace.models import AuditLog, InspectionRecord, LotMove, Station
from inspection_trace.seed import apply_seed, read_seed_tables
from inspection_trace.void_record import void_record

pytestmark = pytest.mark.integration
SAMPLES = Path(__file__).resolve().parents[2] / "samples"


@pytest.fixture
def mcp_engine(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """Create a real throwaway PostgreSQL schema and bind MCP sessions to it."""
    schema = f"mcp_test_{uuid4().hex}"
    admin = get_engine()
    with admin.begin() as conn:
        conn.execute(CreateSchema(schema))

    engine = create_engine(
        get_settings().require_database_url(),
        connect_args={"options": f"-c search_path={schema}"},
    )
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            apply_seed(session, read_seed_tables(SAMPLES / "truth"))
        monkeypatch.setattr(mcp_server, "_open_session", lambda: Session(engine))
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))


def _tool_payload(result: CallToolResult) -> dict[str, object] | list[dict[str, object]]:
    assert not result.is_error, result
    if result.structured_content is not None:
        return result.structured_content
    first = result.content[0]
    assert isinstance(first, TextContent)
    return json.loads(first.text)


def test_mcp_tools_resources_void_filtering_and_audit_log(mcp_engine: Engine) -> None:
    good = SAMPLES / "files" / "MES_OLD_C40_1151103.csv"
    bad = SAMPLES / "files" / "MES_OLD_C40_1151102.csv"
    with Session(mcp_engine) as session:
        good_batch_id = import_file(session, good.name, good.read_bytes())
        bad_batch_id = import_file(session, bad.name, bad.read_bytes())
        with session.begin():
            first_record_id = session.scalar(
                select(InspectionRecord.id).where(
                    InspectionRecord.import_batch_id == good_batch_id,
                    InspectionRecord.source_row_no == 2,
                )
            )
            assert first_record_id is not None
        void_record(session, first_record_id, "OP-0001", "探針接觸不良")

    async def exercise() -> None:
        async with Client(mcp_server.server) as client:
            # Tools: trace_lot, query_records, spc_status, compare_groups, get_import_errors
            trace = _tool_payload(
                await client.call_tool("trace_lot", {"lot_no": "L261102A001", "direction": "up"})
            )
            assert trace["total"] == 2
            assert {link["parent_lot_no"] for link in trace["links"]} == {"ABF-3619", "CORE-5456"}

            summary = _tool_payload(
                await client.call_tool("get_lot_anomaly_summary", {"lot_no": "L261102A001"})
            )
            assert summary["lot_no"] == "L261102A001"
            invalid = await client.call_tool("get_lot_anomaly_summary", {"lot_no": "../invalid"})
            assert invalid.is_error
            records_data = _tool_payload(
                await client.call_tool("query_records", {"station_code": "C40"})
            )
            assert records_data["total"] == 5
            assert all(item["id"] != first_record_id for item in records_data["items"])

            spc_data = _tool_payload(
                await client.call_tool(
                    "spc_status",
                    {"item_code": "CORE_LW", "machine": "LIN-01", "baseline_points": 5},
                )
            )
            assert spc_data["observation_count"] == 5

            groups = _tool_payload(
                await client.call_tool(
                    "compare_groups",
                    {
                        "item_code": "CORE_LW",
                        "start": "2026-11-02T00:00:00+08:00",
                        "end": "2026-11-05T00:00:00+08:00",
                        "group_by": "machine",
                    },
                )
            )
            group_list = (
                groups["result"] if isinstance(groups, dict) and "result" in groups else groups
            )
            assert sum(row["count"] for row in group_list) == 5

            # Sensitive raw_value is stripped from get_import_errors.
            errors = _tool_payload(
                await client.call_tool("get_import_errors", {"batch_id": bad_batch_id})
            )
            assert errors["status"] == "REJECT"
            assert errors["total"] == 2
            assert all("raw_value" not in item for item in errors["errors"])

            # Missing lot -> rejected error and audited as "rejected".
            missing = await client.call_tool("trace_lot", {"lot_no": "MISSING"})
            assert missing.is_error

            # Resources: stations, items, qtime-rules.
            stations_res = await client.read_resource("inspection://stations")
            stations = json.loads(stations_res.contents[0].text)
            assert any(row["code"] == "C40" for row in stations)

            items_res = await client.read_resource("inspection://items")
            items = json.loads(items_res.contents[0].text)
            assert any(row["code"] == "CORE_LW" for row in items)

            qtime_res = await client.read_resource("inspection://qtime-rules")
            rules = json.loads(qtime_res.contents[0].text)
            assert len(rules) >= 1

    asyncio.run(exercise())

    with Session(mcp_engine) as session:
        logs = list(session.scalars(select(AuditLog).order_by(AuditLog.id)))
    assert all(log.channel == "mcp" and log.actor == "local-stdio" for log in logs)
    statuses = {(log.action, log.target, log.detail["status"]) for log in logs}
    assert ("get_lot_anomaly_summary", "L261102A001", "ok") in statuses
    assert ("trace_lot", "L261102A001", "ok") in statuses
    assert ("trace_lot", "MISSING", "rejected") in statuses
    assert ("get_import_errors", str(bad_batch_id), "ok") in statuses
    assert ("read_stations", "stations", "ok") in statuses


def test_mcp_read_only_transaction_blocks_writes_and_audits_failure(mcp_engine: Engine) -> None:
    def attempt_write(session: Session) -> None:
        session.execute(
            text("INSERT INTO station (code, name, seq, active) VALUES ('HACK', 'hack', 999, true)")
        )

    with pytest.raises(ToolError, match="查詢無法完成"):
        mcp_server._query("test_write", "station", attempt_write)

    with Session(mcp_engine) as session:
        assert session.get(Station, "HACK") is None
        log = session.scalar(select(AuditLog).where(AuditLog.action == "test_write"))
        assert log is not None and log.detail == {"status": "failed"}


def test_mcp_statement_timeout_aborts_slow_query_and_audits_failure(
    mcp_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(mcp_server, "STATEMENT_TIMEOUT", "50ms")

    with pytest.raises(ToolError, match="查詢無法完成"):
        mcp_server._query(
            "test_timeout", "sleep", lambda session: session.execute(text("SELECT pg_sleep(0.25)"))
        )

    with Session(mcp_engine) as session:
        log = session.scalar(select(AuditLog).where(AuditLog.action == "test_timeout"))
        assert log is not None and log.detail == {"status": "failed"}


def test_mcp_audit_failure_raises_audit_error_contract(
    mcp_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = 0

    def fail_on_audit_session() -> Session:
        nonlocal calls
        calls += 1
        if calls == 1:
            return Session(mcp_engine)
        raise OperationalError("audit connect", {}, Exception("audit unavailable"))

    monkeypatch.setattr(mcp_server, "_open_session", fail_on_audit_session)
    with pytest.raises(ToolError, match="無法保存 MCP 稽核紀錄"):
        mcp_server._query("trace_lot", "L261102A001", lambda _s: "ok")


def test_mcp_lot_evidence_against_stored_rows(mcp_engine: Engine) -> None:
    lot, other = "L261102A001", "L261102B002"
    start = datetime(2026, 11, 8, tzinfo=UTC)
    sample = SAMPLES / "files" / "MES_OLD_C40_1151103.csv"
    with Session(mcp_engine) as session:
        batch = import_file(session, sample.name, sample.read_bytes())
        with session.begin():
            moves = {
                m.station_code: m
                for m in session.scalars(select(LotMove).where(LotMove.lot_no == lot))
            }
            departure = moves["B20"].end_at
            arrival = departure + timedelta(hours=9)
            moves["B60"].start_at = arrival
            moves["B60"].end_at = arrival + timedelta(minutes=20)
            for i in range(29):
                session.add(
                    InspectionRecord(
                        lot_no=other if i < 21 else lot,
                        item_code="VIA_TOP_D",
                        machine_code="LDR-01",
                        station_code="B20",
                        panel=i + 1,
                        point=1,
                        measured_at=start + timedelta(minutes=i),
                        value=60 if i < 20 else 70,
                        import_batch_id=batch,
                        source_row_no=i + 2,
                        operator="OP-0001",
                    )
                )
        cutoff = start + timedelta(minutes=27)
        stored = list(
            session.scalars(
                select(InspectionRecord)
                .where(
                    InspectionRecord.lot_no == lot,
                    InspectionRecord.item_code == "VIA_TOP_D",
                    InspectionRecord.measured_at <= cutoff,
                )
                .order_by(InspectionRecord.measured_at)
            )
        )
        expected = [(r.id, r.lot_no, r.measured_at, r.value) for r in stored]

    async def exercise() -> None:
        async with Client(mcp_server.server) as client:
            args = {"lot_no": lot, "cutoff": cutoff.isoformat()}
            summary = _tool_payload(await client.call_tool("get_lot_anomaly_summary", args))
            wait = summary["qtime"][0]
            assert (wait["status"], wait["hours"], wait["from_lot_no"], wait["to_lot_no"]) == (
                "over_limit",
                9,
                lot,
                lot,
            )
            assert datetime.fromisoformat(wait["from_end"]) == departure
            assert datetime.fromisoformat(wait["to_start"]) == arrival
            assert {e["parent_lot_no"] for e in summary["links"]} == {"ABF-3619", "CORE-5456"}
            series = next(s for s in summary["series"] if s["item_code"] == "VIA_TOP_D")
            assert (series["machine_code"], series["related_count"], series["signal_count"]) == (
                "LDR-01",
                7,
                7,
            )
            assert series["signals_truncated"]
            assert [p["id"] for p in series["signals"]] == [r[0] for r in expected[:5]]
            assert summary["coverage"] == "complete"
            assert summary["follow_up_queries"] == [
                {
                    "tool": "spc_status",
                    "reason": "signals_truncated",
                    "arguments": {
                        "item_code": "VIA_TOP_D",
                        "machine": "LDR-01",
                        "lot_no": lot,
                        "start": series["start"],
                        "end": series["end"],
                        "baseline_points": series["baseline_points"],
                        "limit": 100,
                    },
                }
            ]
            follow_up = summary["follow_up_queries"][0]
            result = _tool_payload(
                await client.call_tool(follow_up["tool"], follow_up["arguments"])
            )
            assert [
                (p["id"], p["lot_no"], datetime.fromisoformat(p["measured_at"]), p["value"])
                for p in result["signals"]
            ] == expected
            # The flat baseline gives an I signal on every high point and a run at point eight.
            assert result["signals"][-1]["signals"] == ["I_OUTSIDE_3SIGMA", "I_EIGHT_SAME_SIDE"]
            assert all(p["signals"] == ["I_OUTSIDE_3SIGMA"] for p in result["signals"][:-1])
            records = _tool_payload(
                await client.call_tool(
                    "query_records",
                    {
                        "lot_no": lot,
                        "item_code": "VIA_TOP_D",
                        "out_of_spec": True,
                        "end": cutoff.isoformat(),
                    },
                )
            )
            assert records["total"] == len(expected)
            assert {r["id"] for r in records["items"] if r["out_of_spec"]} == {
                r[0] for r in expected
            }
            assert series["signals"] == result["signals"][:5]
            short = _tool_payload(
                await client.call_tool(
                    "get_lot_anomaly_summary",
                    {"lot_no": other, "cutoff": (start + timedelta(minutes=5)).isoformat()},
                )
            )
            assert short["coverage"] == "partial"
            assert (
                next(s for s in short["series"] if s["item_code"] == "VIA_TOP_D")["status"]
                == "insufficient_baseline"
            )
            empty = _tool_payload(
                await client.call_tool(
                    "get_lot_anomaly_summary", {**args, "cutoff": "2026-01-01T00:00:00Z"}
                )
            )
            assert (
                empty["measurement_status"] == "missing_measurements"
                and empty["coverage"] == "missing_measurements"
                and not empty["follow_up_queries"]
                and not empty["series"]
            )
            assert (
                await client.call_tool("get_lot_anomaly_summary", {**args, "lot_no": "UNKNOWN"})
            ).is_error

    asyncio.run(exercise())
