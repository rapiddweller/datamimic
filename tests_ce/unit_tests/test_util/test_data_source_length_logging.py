# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""A database count-query failure must stay OBSERVABLE in normal runtime logs (ERROR),
never demoted to debug: a broken selector, unavailable DB, or invalid count query that
only logs at debug level is invisible in production. Output-cleanliness for machine-
readable modes is handled at the CLI/MCP boundary (stderr redirection), not by muting
the operational logger globally — a merge review caught exactly that regression once."""

import logging
from unittest.mock import Mock

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement
from datamimic_ce.engine.io.api import open_sources
from datamimic_ce.engine.io.clients.operations import rdbms_count_source_query
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.runtime.tasks.sources.length import set_data_source_length
from datamimic_ce.errors import OperationError, TaskConfigError


def _ctx_and_stmt_for_db_source(count_error: Exception) -> tuple[Mock, VariableStatement]:
    client = Mock(spec=RdbmsClient)
    client.count_query_length.side_effect = count_error

    root_ctx = Mock()
    root_ctx.data_source_len = {}
    root_ctx.default_variable_prefix = "__"
    root_ctx.default_variable_suffix = "__"
    root_ctx.sources = open_sources("length-test", lambda _: None, {"db": client})

    ctx = Mock()
    ctx.root = root_ctx

    stmt = object.__new__(VariableStatement)

    stmt.source_line = None

    stmt.source_tag = None
    stmt._name = "row"
    stmt._full_name = "row"
    stmt._source = "db"
    stmt._source_entity = None
    stmt._type = None
    stmt._selector = "SELECT count(*) FROM broken"
    stmt._iteration_selector = None
    stmt._weight_column = None
    stmt._separator = None
    stmt._variable_prefix = None
    stmt._variable_suffix = None
    return ctx, stmt


def test_db_count_query_failure_logs_at_error_level(caplog, monkeypatch) -> None:
    # Other tests run the engine, whose setup_logger() sets propagate=False on the
    # DATAMIMIC logger — force propagation so caplog's root handler sees the record
    # regardless of test execution order (this test passed standalone, failed in-suite).
    monkeypatch.setattr(logging.getLogger("DATAMIMIC"), "propagate", True)
    for exc in (
        ProgrammingError("stmt", {}, Exception("boom")),
        OperationalError("stmt", {}, Exception("db down")),
    ):
        ctx, stmt = _ctx_and_stmt_for_db_source(exc)
        with caplog.at_level(logging.ERROR, logger="DATAMIMIC"):
            caplog.clear()
            set_data_source_length(ctx, stmt)
        error_records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert error_records, f"{type(exc).__name__}: count-query failure produced no ERROR log record"
        assert "Cannot get length of database source" in error_records[0].getMessage()


def test_count_query_rejects_non_rdbms_client() -> None:
    with pytest.raises(TypeError, match="not an RDBMS"):
        rdbms_count_source_query(Mock(), "SELECT 1", "db", "selector")


def test_count_query_failure_returns_none_at_io_owner(caplog, monkeypatch) -> None:
    monkeypatch.setattr(logging.getLogger("DATAMIMIC"), "propagate", True)
    client, exc = Mock(spec=RdbmsClient), OperationalError("stmt", {}, Exception("db down"))
    client.count_query_length.side_effect = exc

    with caplog.at_level(logging.ERROR, logger="DATAMIMIC"):
        caplog.clear()
        result = rdbms_count_source_query(client, "SELECT count(*) FROM broken", "db", "selector")

    assert result is None
    assert any(record.levelno == logging.ERROR for record in caplog.records)


def test_count_query_propagates_unexpected_errors() -> None:
    client = Mock(spec=RdbmsClient)
    client.count_query_length.side_effect = RuntimeError("unexpected")

    with pytest.raises(RuntimeError, match="unexpected"):
        rdbms_count_source_query(client, "SELECT 1", "db", "selector")


@pytest.mark.parametrize("native_type", [ProgrammingError, OperationalError])
def test_portable_count_failure_preserves_native_deferral(native_type, caplog, monkeypatch):
    from datamimic_ce.errors import IssueCode, operation_error

    monkeypatch.setattr(logging.getLogger("DATAMIMIC"), "propagate", True)
    native = native_type("stmt", {}, Exception("unavailable during preflight"))
    wrapped = operation_error(
        code=IssueCode.OPERATION_EXECUTION_FAILED, target="database read", error=native_type.__name__
    )
    wrapped.__cause__ = native
    client = Mock(spec=RdbmsClient)
    client.count_query_length.side_effect = wrapped
    with caplog.at_level(logging.ERROR, logger="DATAMIMIC"):
        result = rdbms_count_source_query(client, "SELECT * FROM __table__", "db", "selector")
    assert result is None
    assert wrapped.__cause__ is native
    assert len([record for record in caplog.records if record.levelno == logging.ERROR]) == 1
    assert "Cannot get length of database source" in caplog.records[-1].getMessage()


@pytest.mark.parametrize("case", ["policy", "uncategorized", "unexpected-cause"])
def test_count_preflight_preserves_other_portable_failures(case):
    from datamimic_ce.errors import IssueCode, OperationError

    issue = (
        IssueCode.OPERATION_READ_ONLY_WRITE_BLOCKED
        if case == "policy"
        else (IssueCode.OPERATION_EXECUTION_FAILED if case == "unexpected-cause" else None)
    )
    error = OperationError("must propagate", issue_code=issue)
    error.__cause__ = (
        ValueError("unexpected") if case == "unexpected-cause" else ProgrammingError("stmt", {}, Exception("native"))
    )
    client = Mock(spec=RdbmsClient)
    client.count_query_length.side_effect = error
    with pytest.raises(OperationError) as caught:
        rdbms_count_source_query(client, "SELECT 1", "db", "selector")
    assert caught.value is error


def test_dynamic_sqlite_selector_defers_preflight_and_returns_actual_rows(tmp_path, monkeypatch):
    import sqlite3

    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest

    monkeypatch.chdir(tmp_path)
    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "dynamic.sqlite") as connection:
        connection.execute("CREATE TABLE items(id INTEGER)")
        connection.executemany("INSERT INTO items VALUES (?)", [(1,), (2,), (3,)])
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(
        '<setup rngSeed="7"><database id="db" dbms="sqlite" database="dynamic"/>'
        '<variable name="table_name" constant="items"/>'
        '<generate name="rows" source="db" selector="SELECT * FROM __table_name__" '
        'distribution="ordered" target=""/></setup>',
        encoding="utf-8",
    )
    result = run(RunRequest(descriptor_path=descriptor, test_mode=True))
    assert result.captured["rows"] == [{"id": 1}, {"id": 2}, {"id": 3}]


def test_nested_sqlite_selector_uses_each_enclosing_row(tmp_path, monkeypatch):
    import sqlite3

    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest

    monkeypatch.chdir(tmp_path)
    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "dynamic.sqlite") as connection:
        connection.execute("CREATE TABLE items(id INTEGER)")
        connection.executemany("INSERT INTO items VALUES (?)", [(1,), (2,), (3,)])
    count_queries = []
    count_query_length = RdbmsClient.count_query_length

    def counted(client, query):
        count_queries.append(query)
        return count_query_length(client, query)

    monkeypatch.setattr(RdbmsClient, "count_query_length", counted)
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(
        '<setup rngSeed="7"><database id="db" dbms="sqlite" database="dynamic"/>'
        '<generate name="outer" count="2"><variable name="choice" generator="IncrementGenerator"/>'
        '<generate name="rows" source="db" selector="SELECT * FROM items WHERE id &lt;= __choice__ ORDER BY id" '
        'distribution="ordered" target=""/></generate></setup>',
        encoding="utf-8",
    )
    result = run(RunRequest(descriptor_path=descriptor, test_mode=True))
    assert result.captured["rows"] == [{"id": 1}, {"id": 1}, {"id": 2}]
    assert count_queries == [
        "SELECT * FROM items WHERE id <= 1 ORDER BY id",
        "SELECT * FROM items WHERE id <= 2 ORDER BY id",
    ]


def test_nested_sqlite_selector_still_rejects_missing_variable(tmp_path, monkeypatch):
    import sqlite3

    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest
    from datamimic_ce.errors import TaskConfigError

    monkeypatch.chdir(tmp_path)
    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "dynamic.sqlite") as connection:
        connection.execute("CREATE TABLE items(id INTEGER)")
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(
        '<setup><database id="db" dbms="sqlite" database="dynamic"/>'
        '<generate name="outer" count="1"><generate name="rows" source="db" '
        'selector="SELECT * FROM items WHERE id=__missing__"/></generate></setup>',
        encoding="utf-8",
    )
    with pytest.raises(TaskConfigError, match="missing"):
        run(RunRequest(descriptor_path=descriptor, test_mode=True))


def _rendered_selector_case() -> tuple[Mock, Mock, VariableStatement]:
    """An outermost statement with a variable placeholder in its database selector (#833 regression)."""
    client = Mock(spec=RdbmsClient)
    client.count_query_length.return_value = 3
    root_ctx = Mock()
    root_ctx.data_source_len = {}
    root_ctx.default_variable_prefix = "__"
    root_ctx.default_variable_suffix = "__"
    root_ctx.sources = open_sources("length-test", lambda _: None, {"db": client})
    ctx = Mock()
    ctx.root = root_ctx
    values = {"from_ts": "2026-01-01 00:00:00", "until_date": "2026-02-01 00:00:00"}
    ctx.evaluate_python_expression.side_effect = lambda expression, **_kwargs: values[expression]
    stmt = object.__new__(VariableStatement)
    stmt.source_line = None
    stmt.source_tag = None
    stmt._name = "data"
    stmt._full_name = "data"
    stmt._source = "db"
    stmt._source_entity = None
    stmt._type = None
    stmt._selector = "SELECT * FROM data WHERE date BETWEEN '__from_ts__' AND '__until_date__'"
    stmt._iteration_selector = None
    stmt._weight_column = None
    stmt._separator = None
    stmt._variable_prefix = None
    stmt._variable_suffix = None
    return ctx, client, stmt


def test_selector_placeholders_are_rendered_before_the_length_count() -> None:
    ctx, client, stmt = _rendered_selector_case()

    set_data_source_length(ctx, stmt)

    client.count_query_length.assert_called_once_with(
        query="SELECT * FROM data WHERE date BETWEEN '2026-01-01 00:00:00' AND '2026-02-01 00:00:00'"
    )
    assert ctx.root.data_source_len[("data", "db", None)] == 3


def test_iteration_selector_placeholders_are_rendered_before_the_length_count() -> None:
    ctx, client, stmt = _rendered_selector_case()
    stmt._selector = None
    stmt._iteration_selector = "SELECT * FROM data WHERE ts > '__from_ts__'"

    set_data_source_length(ctx, stmt)

    client.count_query_length.assert_called_once_with(query="SELECT * FROM data WHERE ts > '2026-01-01 00:00:00'")


def test_row_dependent_iteration_selector_defers_the_length_count() -> None:
    """A field of the current row does not exist during the scan; the read resolves it per row (#851 review)."""
    ctx, client, stmt = _rendered_selector_case()
    stmt._selector = None
    stmt._iteration_selector = "SELECT * FROM data WHERE id = __my_id__"
    ctx.evaluate_python_expression.side_effect = TaskConfigError("unknown name 'my_id'")

    set_data_source_length(ctx, stmt)

    client.count_query_length.assert_not_called()
    assert ctx.root.data_source_len == {}


def test_undefined_variable_in_a_plain_selector_still_fails_early() -> None:
    """Negative control: only the row-dependent iterationSelector is deferred, not a genuinely missing variable."""
    ctx, _client, stmt = _rendered_selector_case()
    ctx.evaluate_python_expression.side_effect = TaskConfigError("unknown name 'missing'")

    with pytest.raises(TaskConfigError):
        set_data_source_length(ctx, stmt)


def test_without_rendering_the_raw_placeholder_reaches_the_client(monkeypatch) -> None:
    """Negative control: the previous length pass sent '__from_ts__' to PostgreSQL, which rejects it (22007)."""
    from datamimic_ce.engine.runtime.tasks.sources import length as length_module

    monkeypatch.setattr(
        length_module, "interpolate_variables", lambda _context, expression, _prefix, _suffix: expression
    )
    ctx, client, stmt = _rendered_selector_case()

    set_data_source_length(ctx, stmt)

    assert client.count_query_length.call_args.kwargs["query"] == stmt.selector
    assert "__from_ts__" in client.count_query_length.call_args.kwargs["query"]


@pytest.mark.parametrize("table_name", ["items", "missing_items"])
def test_sqlite_source_count_and_read_use_statement_name(tmp_path, monkeypatch, table_name):
    import sqlite3
    from pathlib import Path

    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest

    monkeypatch.chdir(tmp_path)
    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "fallback.sqlite") as connection:
        connection.execute("CREATE TABLE items(id INTEGER PRIMARY KEY)")
        connection.execute("CREATE TABLE empty_items(id INTEGER PRIMARY KEY)")
        connection.executemany("INSERT INTO items VALUES (?)", [(1,), (2,), (3,)])
    fixture = Path(__file__).parent / "source_fixtures/sqlite_name_fallback.xml"
    descriptor = tmp_path / "model.xml"
    descriptor.write_text(fixture.read_text().replace('name="items"', f'name="{table_name}"'), encoding="utf-8")

    if table_name == "missing_items":
        with pytest.raises(OperationError, match="db.missing_items") as caught:
            run(RunRequest(descriptor_path=descriptor, test_mode=True))
        assert caught.value.location.attribute == "name"
    else:
        result = run(RunRequest(descriptor_path=descriptor, test_mode=True))
        assert result.captured["items"] == [{"id": 1}, {"id": 2}, {"id": 3}]
        assert result.captured.get("empty_items", []) == []
