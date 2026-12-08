"""Unit tests for MCP protocol declarations and query/audit error-handling contracts."""

import asyncio
from types import TracebackType

import pytest
from mcp import Client
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy.exc import OperationalError

from inspection_trace import mcp_server
from inspection_trace.mcp_server import server
from inspection_trace.services.errors import QueryError


class _FakeSession:
    """Minimal Session stand-in for testing _query/_audit transaction & error contracts."""

    def __init__(self, *, fail_on_add: bool = False) -> None:
        self.executed: list[str] = []
        self.added: list[object] = []
        self.fail_on_add = fail_on_add

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    def begin(self) -> "_FakeSession":
        return self

    def execute(self, statement: object, params: object = None) -> None:
        self.executed.append(str(statement))

    def add(self, row: object) -> None:
        if self.fail_on_add:
            raise OperationalError("INSERT audit_log", {}, Exception("audit db down"))
        self.added.append(row)


def test_mcp_declares_bounded_read_tools_and_investigation_context() -> None:
    async def check() -> None:
        async with Client(server) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools} == {
                "get_lot_anomaly_summary",
                "trace_lot",
                "get_lot_history",
                "check_qtime",
                "query_records",
                "spc_status",
                "compare_groups",
                "get_import_errors",
            }
            assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools)
            assert len((await client.list_resources()).resources) == 3
            assert {prompt.name for prompt in (await client.list_prompts()).prompts} == {
                "investigate_anomaly"
            }
            prompt_res = await client.get_prompt("investigate_anomaly", {"subject": "L261102A001"})
            prompt_text = prompt_res.messages[0].content.text
            assert "out_of_spec=true" in prompt_text and "OUT_OF_SPEC" in prompt_text
            assert "coverage" in prompt_text and "follow_up_queries" in prompt_text
            rejected = await client.call_tool(
                "trace_lot", {"lot_no": "L261102A001", "max_depth": 11}
            )
            assert rejected.is_error

    asyncio.run(check())


def test_query_and_audit_use_separate_sessions_and_preserve_error_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sessions: list[_FakeSession] = []

    def open_ok() -> _FakeSession:
        session = _FakeSession()
        sessions.append(session)
        return session

    monkeypatch.setattr(mcp_server, "_open_session", open_ok)

    # Success path: first session is read-only query, second session writes audit "ok".
    assert mcp_server._query("trace_lot", "L1", lambda _s: "value") == "value"
    assert len(sessions) == 2
    assert any("SET TRANSACTION READ ONLY" in sql for sql in sessions[0].executed)
    assert any("statement_timeout" in sql for sql in sessions[0].executed)
    assert sessions[1].added[0].detail == {"status": "ok"}  # type: ignore[attr-defined]

    # QueryError -> audited as "rejected", exposes QueryError.detail.
    sessions.clear()
    with pytest.raises(ToolError, match="找不到這個批號"):
        mcp_server._query(
            "trace_lot",
            "MISSING",
            lambda _s: (_ for _ in ()).throw(QueryError(404, "找不到這個批號")),
        )
    assert len(sessions) == 2
    assert sessions[1].added[0].detail == {"status": "rejected"}  # type: ignore[attr-defined]

    # SQLAlchemyError -> audited as "failed", returns generic message (no raw SQL leak).
    sessions.clear()

    def boom(_s: object) -> None:
        raise OperationalError("SELECT 1", {}, Exception("sensitive db detail"))

    with pytest.raises(ToolError, match="查詢無法完成"):
        mcp_server._query("trace_lot", "L1", boom)
    assert len(sessions) == 2
    assert sessions[1].added[0].detail == {"status": "failed"}  # type: ignore[attr-defined]

    # Audit write failure raises dedicated ToolError (both after ok and after query failure).
    monkeypatch.setattr(mcp_server, "_open_session", lambda: _FakeSession(fail_on_add=True))
    with pytest.raises(ToolError, match="無法保存 MCP 稽核紀錄"):
        mcp_server._query("trace_lot", "L1", lambda _s: "ok")
    with pytest.raises(ToolError, match="無法保存 MCP 稽核紀錄"):
        mcp_server._query("trace_lot", "L1", boom)
