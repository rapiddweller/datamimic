# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""The client side of clear and drop (BC-4.0-016): the SQL and MongoDB operations, the per-client operation sets and
the count gate. Model-level behavior is pinned by integration_tests/test_clear_drop_operations."""

from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError

from datamimic_ce.engine.dsl.api import GenerateStatement
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.targets import ExportOperation, split_targets
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import META_TARGET_ENTITY
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.api import client_export_operations, new_export_settings, open_sources
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
from datamimic_ce.engine.io.exporters.core.exporter_context import ExporterContext
from datamimic_ce.engine.io.exporters.registry import create_exporter_list
from datamimic_ce.errors import IssueCode, OperationError


def _sql_client(path, read_only=False) -> RdbmsClient:
    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms=Dbms.SQLITE,
            host=None,
            port=None,
            user=None,
            password=None,
            database="test",
            db_schema=None,
            read_only=read_only,
        )
    )
    client.engine = create_engine(f"sqlite:///{path}")
    return client


def test_sql_clear_removes_every_row_and_keeps_the_table(tmp_path, dm_caplog):
    client = _sql_client(tmp_path / "t.db")
    client.execute_sql_script(
        "CREATE TABLE Rows(id INTEGER PRIMARY KEY); INSERT INTO Rows VALUES (1); INSERT INTO Rows VALUES (2)"
    )
    client.clear_table("rows")  # the table name matches case-insensitively, as for delete
    assert client.get("SELECT id FROM Rows") == []
    client.execute_sql_script("INSERT INTO Rows VALUES (3)")  # the table is still there
    assert (
        "OPERATION | rdbms.clear | table=Rows | action=clear | backend_action=delete_all | deleted_count=2"
        in dm_caplog.text
    )


def test_sql_clear_on_a_missing_table_is_a_catalog_error(tmp_path):
    with pytest.raises(OperationError) as caught:
        _sql_client(tmp_path / "t.db").clear_table("missing")
    assert caught.value.issue_code is IssueCode.OPERATION_EXECUTION_FAILED


def test_sql_clear_is_blocked_on_a_read_only_connection(tmp_path):
    with pytest.raises(OperationError) as caught:
        _sql_client(tmp_path / "t.db", read_only=True).clear_table("rows")
    assert caught.value.issue_code is IssueCode.OPERATION_READ_ONLY_WRITE_BLOCKED


class _Engine:
    """A stand-in engine: records the statements and can refuse TRUNCATE."""

    def __init__(self, dialect: str, refuse_truncate: bool = False) -> None:
        self.dialect = MagicMock()
        self.dialect.name = dialect
        self.dialect.identifier_preparer.format_table.return_value = '"s"."t"'
        self.statements: list[str] = []
        self._refuse_truncate = refuse_truncate

    @contextmanager
    def begin(self):
        connection = MagicMock()

        def execute(statement):
            self.statements.append(str(statement))
            if self._refuse_truncate and "TRUNCATE" in str(statement):
                raise OperationalError("TRUNCATE", {}, Exception("referenced by a foreign key"))
            result = MagicMock()
            result.rowcount = 4
            return result

        connection.execute = execute
        yield connection


@pytest.mark.parametrize(
    ("dialect", "action", "deleted", "first_statement"),
    [
        ("postgresql", "truncate", None, 'TRUNCATE TABLE "s"."t"'),
        ("mssql", "truncate", None, 'TRUNCATE TABLE "s"."t"'),
        ("oracle", "delete_all", 4, "DELETE FROM t"),
        ("mysql", "delete_all", 4, "DELETE FROM t"),
    ],
)
def test_clear_uses_truncate_on_postgresql_and_mssql_and_delete_elsewhere(dialect, action, deleted, first_statement):
    from sqlalchemy import Column, Integer, MetaData, Table

    table = Table("t", MetaData(), Column("id", Integer, primary_key=True))
    engine = _Engine(dialect)
    assert RdbmsClient._truncate_or_delete_all(engine, table) == (action, deleted)
    assert engine.statements[0] == first_statement


def test_a_refused_truncate_falls_back_to_a_full_delete_with_a_row_count():
    from sqlalchemy import Column, Integer, MetaData, Table

    table = Table("t", MetaData(), Column("id", Integer, primary_key=True))
    engine = _Engine("postgresql", refuse_truncate=True)
    assert RdbmsClient._truncate_or_delete_all(engine, table) == ("delete_all", 4)
    assert [statement.split()[0] for statement in engine.statements] == ["TRUNCATE", "DELETE"]


def _mongo(monkeypatch, read_only=False):
    collection = MagicMock()
    collection.delete_many.return_value.deleted_count = 5
    connection = {"test": {"orders": collection}}

    @contextmanager
    def connect():
        yield connection

    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test", read_only=read_only))
    monkeypatch.setattr(client, "_create_connection", connect)
    return client, collection


def test_mongo_clear_deletes_all_documents_and_keeps_the_collection(monkeypatch, dm_caplog):
    client, collection = _mongo(monkeypatch)
    client.clear_collection("orders")
    collection.delete_many.assert_called_once_with({})
    collection.drop.assert_not_called()
    assert "OPERATION | mongodb.clear | collection=orders | action=clear | deleted_count=5" in dm_caplog.text


def test_mongo_drop_removes_the_collection(monkeypatch, dm_caplog):
    client, collection = _mongo(monkeypatch)
    client.drop_collection("orders")
    collection.drop.assert_called_once_with()
    collection.delete_many.assert_not_called()
    assert "OPERATION | mongodb.drop | collection=orders | action=drop" in dm_caplog.text


def test_mongo_clear_and_drop_are_blocked_on_a_read_only_connection(monkeypatch):
    client, collection = _mongo(monkeypatch, read_only=True)
    for attempt in (lambda: client.clear_collection("orders"), lambda: client.drop_collection("orders")):
        with pytest.raises(OperationError) as caught:
            attempt()
        assert caught.value.issue_code is IssueCode.OPERATION_READ_ONLY_WRITE_BLOCKED
    collection.delete_many.assert_not_called()
    collection.drop.assert_not_called()


def test_mongo_clear_rejects_a_blank_collection(monkeypatch):
    client, _ = _mongo(monkeypatch)
    with pytest.raises(ValueError, match="collection name"):
        client.clear_collection("  ")


def test_the_target_suffix_names_a_typed_operation():
    assert ExportOperation.from_target("db.clear") == ("db", ExportOperation.CLEAR)
    assert ExportOperation.from_target("mongo.drop") == ("mongo", ExportOperation.DROP)
    assert ExportOperation.from_target("db.deleted") is None
    assert ExportOperation.from_target("CSV") is None
    assert split_targets("db.clear, CSV(separator=',')") == ["db.clear", "CSV(separator=',')"]


def _context_with(descriptor_dir, name, client):
    return ExporterContext(
        sources=open_sources("clear-drop", lambda _name: None, {name: client}),
        settings=new_export_settings(descriptor_dir, "utf-8", ",", "\n", False),
        memstore_manager=MagicMock(),
        test_result_exporter=None,
    )


def test_catalog_edits_cannot_enable_drop_for_sql(tmp_path):
    catalog = client_export_operations()
    catalog["database"].append(ExportOperation.DROP)
    assert ExportOperation.DROP not in client_export_operations()["database"]
    sql = _context_with(tmp_path, "db", _sql_client(tmp_path / "catalog.db"))
    with pytest.raises(OperationError) as error:
        create_exporter_list(sql, "rows", None, ["db.drop"])
    assert error.value.issue_code is IssueCode.OPERATION_INTENT_INVALID


def test_the_operation_set_depends_on_the_client_family(tmp_path):
    sql = _context_with(tmp_path, "db", _sql_client(tmp_path / "t.db"))
    with pytest.raises(OperationError) as drop:
        create_exporter_list(sql, "rows", None, ["db.drop"])
    assert drop.value.issue_code is IssueCode.OPERATION_INTENT_INVALID
    assert "drop is supported only for MongoDB collections" in str(drop.value)
    with pytest.raises(ValueError, match=r"Allowed operations: update, upsert, delete, clear\."):
        create_exporter_list(sql, "rows", None, ["db.patch"])
    mongo = _context_with(
        tmp_path, "mongo", MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="test"))
    )
    with pytest.raises(ValueError, match=r"Allowed operations: update, upsert, delete, clear, drop\."):
        create_exporter_list(mongo, "rows", None, ["mongo.patch"])
    with_operation, without_operation = create_exporter_list(mongo, "rows", None, ["mongo.drop"])
    assert [operation for _, operation in with_operation] == [ExportOperation.DROP]
    assert without_operation == []


def test_clear_and_drop_need_no_count_but_delete_still_does():
    assert GenerateModel(name="c", target="db.clear", targetEntity="t")
    assert GenerateModel(name="c", target="mongo.drop", targetEntity="t")
    with pytest.raises(ValidationError, match="Missing attribute 'count'"):
        GenerateModel(name="c", target="db.delete")
    with pytest.raises(ValidationError, match="Missing attribute 'count'"):
        GenerateModel(name="c", target="db.deleted")


@pytest.mark.parametrize(
    "target",
    [
        "db.clear",
        "db.clear()",
        "db.clear(x=1)",
        " db.clear ",
        "db . clear",
        "db.clear( )",
        "mongo.drop()",
        "db.delete()",
    ],
)
def test_the_operation_is_read_the_way_the_exporter_registry_reads_the_target(target):
    from datamimic_ce.engine.dsl.targets import parse_export_targets, resolve_target_client

    (parsed,) = parse_export_targets(target)
    assert parsed.operation is not None
    assert ExportOperation.from_target(target) == (parsed.base_name, parsed.operation)
    assert resolve_target_client(target) == resolve_target_client(parsed) == (parsed.base_name, parsed.operation)


@pytest.mark.parametrize("target", ["CSV", "db", "db.patch", "db.clear.extra", "1 +", "db.clear[0]"])
def test_a_target_that_is_not_a_client_operation_has_none(target):
    from datamimic_ce.engine.dsl.targets import resolve_target_client

    assert resolve_target_client(target) == (target, None)
    assert ExportOperation.from_target(target) is None


@pytest.mark.parametrize("target", ["db()", "'db'", "ConsoleExporter()", "db.patch()"])
def test_plain_and_unknown_targets_use_the_parsed_name(target):
    from datamimic_ce.engine.dsl.targets import parse_export_targets, resolve_target_client

    (parsed,) = parse_export_targets(target)
    assert resolve_target_client(target) == resolve_target_client(parsed) == (parsed.name, None)


def test_row_dispatch_refuses_clear_and_drop_whatever_reached_it():
    from datamimic_ce.engine.io.exporters.database.database_exporter import DatabaseExporter
    from datamimic_ce.engine.io.exporters.session import consume_exporters

    client = MagicMock()
    exporter = DatabaseExporter(client)
    for operation in (ExportOperation.CLEAR, ExportOperation.DROP):
        with pytest.raises(OperationError) as caught:
            consume_exporters(("rows", [{}]), [{}], "rows", [(exporter, operation)], [], MagicMock())
        assert caught.value.issue_code is IssueCode.OPERATION_INTENT_INVALID
    client.clear_table.assert_not_called()
    consume_exporters(
        ("rows", [], {META_TARGET_ENTITY: "items"}),
        [],
        "rows",
        [(exporter, ExportOperation.CLEAR)],
        [],
        MagicMock(),
        True,
    )
    client.clear_table.assert_called_once_with("items")


def _delete_statement(**attributes: str):
    return GenerateStatement(GenerateModel(name="d", target="db.delete", **attributes), None)


def test_a_delete_of_a_database_source_needs_a_selector():
    assert _delete_statement(source="db").delete_intent_problem(source_is_database=True) is not None
    selected = _delete_statement(source="db", selector="SELECT id FROM t")
    assert selected.delete_intent_problem(source_is_database=True) is None


@pytest.mark.parametrize("selector", ["", "   "])
def test_a_blank_selector_is_no_selector_for_a_delete_of_a_database_source(selector):
    assert _delete_statement(source="db", selector=selector).delete_intent_problem(source_is_database=True) is not None


def test_a_delete_needs_no_selector_for_a_file_source_or_generated_rows():
    assert _delete_statement(source="ids.csv").delete_intent_problem(source_is_database=False) is None
    assert _delete_statement(count="2").delete_intent_problem(source_is_database=False) is None


@pytest.mark.parametrize("target", ["'db-prod.clear'", '"db.drop"', "'db.update'", "'db-prod.upsert'", "('db.delete')"])
def test_quoted_names_cannot_authorize_client_operations(tmp_path, target):
    from datamimic_ce.engine.dsl.targets import names_statement_operation, parse_export_targets, resolve_target_client
    from datamimic_ce.errors import ExportConfigError

    assert resolve_target_client(target) == (target, None)
    assert ExportOperation.from_target(target) is None
    assert not names_statement_operation(target)
    with pytest.raises(ValueError, match="unquoted"):
        parse_export_targets(target)
    context = _context_with(tmp_path, "db-prod", _sql_client(tmp_path / "t.db"))
    with pytest.raises(ExportConfigError) as error:
        create_exporter_list(context, "rows", None, [target])
    assert error.value.issue_code is IssueCode.EXPORT_TARGET_PARSE_FAILED


def test_quoted_client_operation_is_rejected_by_authoring_before_io():
    from datamimic_ce.authoring.adapters.linter import lint_source

    xml = (
        '<setup rngSeed="1"><database id="db-prod" dbms="sqlite" database="a"/>'
        """<generate name="c" count="1" target="'db-prod.clear'"/></setup>"""
    )
    (error,) = [item for item in lint_source(xml).diagnostics if item.rule == "DM401"]
    assert "unquoted" in error.message
    with pytest.raises(ValidationError, match="Missing attribute 'count'"):
        GenerateModel(name="c", target="'db-prod.clear'", targetEntity="items")


@pytest.mark.parametrize("target", ["db-prod.clear", "class.clear", "db.clear.extra"])
def test_invalid_client_names_never_become_operations_on_direct_construction(target: str) -> None:
    from datamimic_ce.engine.dsl.targets import ExportTarget

    assert ExportTarget(target, None).operation is None
    assert ExportOperation.from_target(target) is None
