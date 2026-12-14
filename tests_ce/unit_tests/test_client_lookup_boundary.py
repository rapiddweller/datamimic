from pathlib import Path
from types import SimpleNamespace

import pytest

from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import open_sources
from datamimic_ce.engine.io.clients.client import Client
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.engine.io.data_sources import router as io_source_router
from datamimic_ce.engine.io.exporters.core import routing
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.storage.memstore_manager import MemstoreManager
from datamimic_ce.engine.runtime.tasks.generate import task as generate_task_module
from datamimic_ce.engine.runtime.tasks.generate.task import GenerateTask
from datamimic_ce.engine.runtime.tasks.sources import generate as generate_source_module


def _context(clients: dict[str, Client]) -> SetupContext:
    stores = MemstoreManager()
    return SetupContext(
        memstore_manager=stores,
        task_id="lookup-test",
        test_mode=True,
        test_result_exporter=TestResultExporter(),
        default_separator="|",
        default_locale="en",
        default_dataset="US",
        use_mp=False,
        descriptor_dir=Path("."),
        num_process=1,
        default_variable_prefix="{{",
        default_variable_suffix="}}",
        default_line_separator="\n",
        sources=open_sources("lookup-test", stores.find_memstore, clients),
    )


def test_only_requested_named_bindings_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    mongo = Client()
    borrowed = Client()
    context = _context({"mongo": mongo, "present": borrowed, "other": Client()})
    monkeypatch.setattr(routing, "is_mongodb_client", lambda client: client is mongo)

    facts = routing.describe_targets(
        context.sources, {"present", "mongo.upsert()", "unknown", "malformed.upsert.extra"}
    )
    assert facts.configured_clients == {"mongo": None, "present": None}
    assert facts.has_mongodb_upsert is True


def test_database_lookup_uses_exact_source_names_without_target_parsing() -> None:
    from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient

    client = object.__new__(RdbmsClient)
    scope = open_sources("exact-source", lambda _: None, {"db": client, "named.delete": client, "other": Client()})
    assert scope.is_database("db")
    assert scope.is_database("named.delete")
    assert not scope.is_database("db.delete")
    assert not scope.is_database("other")
    assert not scope.is_database(None)


def test_mapping_client_predicate_exceptions_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    class LookupFailure(RuntimeError):
        pass

    def fail_predicate(_client: Client) -> bool:
        raise LookupFailure("predicate")

    monkeypatch.setattr(routing, "is_mongodb_client", fail_predicate)
    scope = open_sources("target-facts-test", lambda _: None, {"mongo": Client()})
    with pytest.raises(LookupFailure, match="predicate"):
        routing.describe_targets(scope, {"mongo.upsert"})


def test_generate_task_only_changes_zero_count_for_mongodb_upsert(monkeypatch: pytest.MonkeyPatch) -> None:
    mongo = Client()
    monkeypatch.setattr(routing, "is_mongodb_client", lambda client: client is mongo)
    monkeypatch.setattr(generate_task_module, "set_data_source_length", lambda *_: None)

    def determine(target: str, client: Client) -> int:
        context = _context({"mongo": client})
        statement = SimpleNamespace(
            source_tag=None,
            source_line=None,
            declared_count=0,
            source_exhaustible=False,
            source=None,
            selector=None,
            targets={target},
            name="rows",
            full_name="rows",
            cyclic=False,
            distribution=None,
            sub_statements=[],
            get_time_series_config=lambda: None,
        )
        return GenerateTask(statement)._determine_count(context)

    assert determine("mongo.delete", mongo) == 0
    assert determine("mongo.upsert", Client()) == 0
    assert determine("mongo.upsert", mongo) == 1


@pytest.mark.parametrize(("target", "expected"), [("mongo.upsert", [{}]), ("mongo.delete", [])])
def test_source_loader_preserves_empty_mongodb_read_behavior(
    monkeypatch: pytest.MonkeyPatch, target: str, expected: list[dict[str, object]]
) -> None:
    mongo = Client()
    context = _context({"mongo": mongo})
    monkeypatch.setattr(routing, "is_mongodb_client", lambda client: client is mongo)
    monkeypatch.setattr(io_source_router, "is_mongodb_client", lambda client: client is mongo)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_type", lambda *_: [])

    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="mongo",
        source_declaration=SourceDeclaration(
            source_entity="rows",
            source_type=None,
            separator=None,
            selector=None,
            script=None,
            where=None,
            offset=0,
            columns=None,
            source_scripted=False,
        ),
        weighted_entity_problem=lambda: None,
        variable_prefix=None,
        variable_suffix=None,
        cyclic=False,
        full_name="rows",
        name="rows",
        targets={target},
    )
    rows, _ = generate_source_module.load_generate_source(context, statement, DataSourcePagination(skip=0, limit=1))
    assert rows == expected


def test_named_extension_reads_query_and_table_from_configured_run(tmp_path):
    from datamimic_ce.engine.dsl.api import Dbms
    from datamimic_ce.engine.io.api import (
        NamedQuery,
        NamedTable,
        count_source,
        execute_sql_script,
        read_rows,
    )
    from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig

    config = RdbmsConnectionConfig(
        dbms=Dbms.SQLITE,
        database=str(tmp_path / "mapping.sqlite"),
        host=None,
        port=None,
        user=None,
        password=None,
        db_schema=None,
    )
    with open_sources("named-extension-test", lambda _: None, {"wrong_kind": Client()}) as scope:
        scope.bind({"mapping": config})
        execute_sql_script(scope, "mapping", "CREATE TABLE rows (id INTEGER); INSERT INTO rows VALUES (7);")
        assert count_source(NamedTable("mapping", "rows"), scope) == 1
        assert read_rows(scope, NamedQuery("mapping", "SELECT id FROM rows")).rows == [{"id": 7}]

        for name, message in [("missing", "not found"), ("wrong_kind", "not a DatabaseClient")]:
            with pytest.raises(ValueError, match=message):
                read_rows(scope, NamedQuery(name, "SELECT id FROM rows"))
            with pytest.raises(ValueError, match=message):
                count_source(NamedTable(name, "rows"), scope)
