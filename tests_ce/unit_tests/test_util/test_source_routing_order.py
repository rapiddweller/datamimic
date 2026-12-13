"""Event-order contracts at the source-routing boundary."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from inspect import signature
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call

import pytest
from bson.decimal128 import Decimal128
from sqlalchemy import create_engine

from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement
from datamimic_ce.engine.dsl.vocabulary import source_capabilities
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration, SourceFileFormat
from datamimic_ce.engine.io import api as io_api
from datamimic_ce.engine.io.api import CountSourceRequest, Memstore, VariableSourceRequest, count_source, open_sources
from datamimic_ce.engine.io.clients.database_client import DatabaseClient
from datamimic_ce.engine.io.clients.mongodb_client import MongoDBClient
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import MongoDBConnectionConfig
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.engine.io.data_sources import router as io_source_router
from datamimic_ce.engine.io.data_sources import variable as io_variable_sources
from datamimic_ce.engine.io.data_sources.boundary.models import GenerateSourceRequest, GenerateSourceRows
from datamimic_ce.engine.io.data_sources.router import (
    _select_reference_rows,
)
from datamimic_ce.engine.io.data_sources.selection import select_rows
from datamimic_ce.engine.io.exporters.core import routing as io_exporter_routing
from datamimic_ce.engine.io.files.readers import FileUtil, weighted_csv_has_header
from datamimic_ce.engine.runtime.tasks.sources import chunk_source_reader
from datamimic_ce.engine.runtime.tasks.sources import generate as generate_source_router
from datamimic_ce.engine.runtime.tasks.sources import length as length_source_router
from datamimic_ce.engine.runtime.tasks.sources import nested as nested_source_router
from datamimic_ce.engine.runtime.tasks.sources import variable as variable_sources
from datamimic_ce.engine.runtime.tasks.sources.chunk_source_reader import ChunkSourceReader
from datamimic_ce.engine.runtime.tasks.sources.nested import window_nested_key_rows
from datamimic_ce.errors import IssueCode, TaskConfigError


def _sources(clients=None, memstore=None, *, lookup=None):
    return open_sources("source-test", lookup if lookup is not None else lambda _: memstore, clients or {})


def _declaration(entity=None, offset=0, *, columns=None, selector=None, source_scripted=None) -> SourceDeclaration:
    return SourceDeclaration(
        source_entity=entity,
        source_type=None,
        separator=None,
        selector=selector,
        script=None,
        where=None,
        offset=offset,
        columns=columns,
        source_scripted=source_scripted,
    )


def _file_request(source, directory, name, separator, cyclic, start, end, offset, entity):
    page = DataSourcePagination(start, end - start) if start is not None and end is not None else None
    return GenerateSourceRequest(
        declaration=_declaration(entity, offset),
        source=source,
        descriptor_dir=directory,
        name=name,
        separator=separator,
        source_scripted=False,
        where=None,
        selector=None,
        page=page,
        cyclic=cyclic,
        targets=set(),
    )


def test_nested_key_window_preserves_order_and_noncyclic_bounds() -> None:
    rows = [{"id": 1}, {"id": 2}]

    assert window_nested_key_rows(rows, 2, False) == rows
    assert window_nested_key_rows(rows, 0, False) == []
    selected = window_nested_key_rows(rows, 5, False)
    assert selected == rows
    assert selected[0] is rows[0]


def test_nested_key_cyclic_window_wraps_with_independent_deep_copies() -> None:
    rows = [{"id": 1, "nested": {"value": "original"}}, {"id": 2, "nested": {"value": "second"}}]

    selected = window_nested_key_rows(rows, 3, True)

    assert [row["id"] for row in selected] == [1, 2, 1]
    assert selected[0] is not rows[0]
    assert selected[2] is not selected[0]
    selected[2]["nested"]["value"] = "changed"
    assert selected[0]["nested"]["value"] == "original"
    assert rows[0]["nested"]["value"] == "original"


@pytest.mark.parametrize(
    "distribution,cyclic,selection",
    [
        (None, None, None),
        (SourceDistribution.RANDOM, False, None),
        (None, True, SourceDistribution.ORDERED),
        (SourceDistribution.RANDOM, True, SourceDistribution.RANDOM),
        (SourceDistribution.ORDERED, False, SourceDistribution.ORDERED),
        (SourceDistribution.CUMULATED, False, SourceDistribution.CUMULATED),
    ],
)
def test_io_reference_selection_and_shared_cycle(distribution, cyclic, selection):
    assert io_api.reference_uses_shared_cycle(distribution, cyclic) is (selection is not None)
    assert io_source_router._reference_distribution(distribution, cyclic) is selection


def test_io_reference_sqlite_selection_and_memstore_rejection(sqlite_client):
    sqlite_client.execute_sql_script("CREATE TABLE items(id INTEGER); INSERT INTO items VALUES (1),(2),(3),(4)")
    scope = _sources({"db": sqlite_client})
    request = io_api.ReferenceSourceRequest(
        source="db",
        source_type="items",
        keys=["id"],
        target_fields=["fk"],
        name="item",
        page=None,
        distribution=None,
        cyclic=True,
        unique=False,
        seed=42,
        rng=None,
    )
    assert [row["fk"] for row in io_api.read_reference(scope, request)] == [1, 2, 3, 4]
    shuffled = replace(request, distribution=SourceDistribution.RANDOM)
    assert [row["fk"] for row in io_api.read_reference(scope, shuffled)] == [3, 2, 4, 1]
    unique = replace(request, unique=True, cyclic=False, page=DataSourcePagination(skip=4, limit=1))
    with pytest.raises(ValueError, match="only 4 distinct available"):
        io_api.read_reference(scope, unique)
    with pytest.raises(TaskConfigError) as caught:
        io_api.read_reference(_sources(memstore=Memstore("db")), request)
    assert caught.value.issue_code is IssueCode.TASK_REFERENCE_UNSUPPORTED_SOURCE


def test_random_reference_requires_rng_only_for_positive_windows() -> None:
    rows = [{"id": 1}]
    pagination = DataSourcePagination(skip=0, limit=1)

    with pytest.raises(TypeError, match="Random source is required"):
        _select_reference_rows(
            rows,
            pagination,
            False,
            None,
            False,
            1,
            "<reference> 'items'",
            None,
        )

    assert (
        _select_reference_rows(
            rows,
            DataSourcePagination(skip=0, limit=0),
            False,
            None,
            False,
            1,
            "<reference> 'items'",
            None,
        )
        == []
    )


def test_ordered_reference_rejects_window_past_source() -> None:
    with pytest.raises(ValueError, match="Ordered reference.*exhausted after 2 rows"):
        _select_reference_rows(
            [{"id": 1}, {"id": 2}],
            DataSourcePagination(skip=0, limit=3),
            False,
            SourceDistribution.ORDERED,
            False,
            1,
            "<reference> 'items'",
            None,
        )


def _variable_statement(source: str, *, full_name: str, source_entity: str = "rows") -> VariableStatement:
    statement = object.__new__(VariableStatement)
    statement.source_line = None
    statement.source_tag = None
    statement._full_name = full_name
    statement._name = full_name
    statement._source = source
    statement._source_entity = source_entity
    statement._type = None
    statement._separator = None
    statement._selector = None
    statement._iteration_selector = None
    statement._weight_column = None
    statement._variable_prefix = None
    statement._variable_suffix = None
    statement._blank_selector_attribute = None
    return statement


@pytest.mark.parametrize(
    "file_format,distribution,unique,forced,attribute",
    [
        (SourceFileFormat.CSV, SourceDistribution.ORDERED, True, True, None),
        (SourceFileFormat.WEIGHTED_CSV, SourceDistribution.RANDOM, False, False, None),
        (SourceFileFormat.WEIGHTED_CSV, SourceDistribution.RANDOM, True, False, "source"),
        (SourceFileFormat.WEIGHTED_CSV, SourceDistribution.RANDOM, False, True, "source"),
        (SourceFileFormat.WEIGHTED_CSV, SourceDistribution.ORDERED, False, False, "source"),
        (SourceFileFormat.WEIGHTED_ENTITY_CSV, SourceDistribution.RANDOM, True, False, None),
        (SourceFileFormat.WEIGHTED_ENTITY_CSV, SourceDistribution.CUMULATED, False, False, "distribution"),
    ],
)
def test_dsl_variable_source_conflict(file_format, distribution, unique, forced, attribute):
    conflict = source_capabilities.variable_source_conflict(file_format, distribution, unique, forced)
    if attribute is None:
        assert conflict is None
    else:
        guidance = {
            "source": "Scalar weighted CSV samples with replacement; remove unique/storage "
            "and use random distribution.",
            "distribution": "A weighted entity file draws one row by its weight column; remove distribution.",
        }
        assert conflict == (attribute, guidance[attribute])


def test_missing_weight_column_is_a_file_fact_not_a_declaration_conflict(tmp_path):
    source = tmp_path / "items.wgt.ent.csv"
    source.write_text("id|chance\n1|3\n", encoding="utf-8")
    assert (
        source_capabilities.variable_source_conflict(
            SourceFileFormat.WEIGHTED_ENTITY_CSV, SourceDistribution.RANDOM, None, False
        )
        is None
    )
    assert FileUtil.read_csv_having_weight_column(source, "weight", "|") == ([], [])
    assert FileUtil.read_csv_having_weight_column(source, "chance", "|") == ([3.0], [{"id": "1"}])


def test_variable_planner_uses_dsl_rejection_before_read(monkeypatch):
    statement = _variable_statement("items.csv", full_name="item")
    statement._distribution = SourceDistribution.RANDOM
    statement._unique = False
    conflict = Mock(return_value=("source", "Provider rejected this pool."))
    monkeypatch.setattr(variable_sources, "variable_source_conflict", conflict)
    with pytest.raises(TaskConfigError, match="Provider rejected this pool") as caught:
        variable_sources.plan_variable_source(
            SimpleNamespace(default_separator="|"), statement, None, force_full_pool=True
        )
    assert caught.value.issue_code is IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED
    conflict.assert_called_once_with(SourceFileFormat.CSV, SourceDistribution.RANDOM, False, force_full_pool=True)


def test_length_cache_keeps_same_named_sources_separate() -> None:
    root = Mock()
    root.data_source_len = {}
    root.descriptor_dir = Path("/descriptor")
    root.default_separator = "|"
    first, second = Mock(), Mock()
    first.get_data_len_by_type.return_value = 2
    second.get_data_len_by_type.return_value = 5
    root.sources = _sources(lookup={"first": first, "second": second}.get)
    context = SimpleNamespace(root=root)

    length_source_router.set_data_source_length(context, _variable_statement("first", full_name="consumer"))
    length_source_router.set_data_source_length(context, _variable_statement("second", full_name="consumer"))

    assert root.data_source_len == {("consumer", "first", None): 2, ("consumer", "second", None): 5}
    first.get_data_len_by_type.assert_called_once_with("rows")
    second.get_data_len_by_type.assert_called_once_with("rows")


def test_variable_selector_is_eager_but_iteration_selector_is_row_deferred(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object()
    context = SimpleNamespace(
        default_separator="|",
        default_variable_prefix="{{",
        default_variable_suffix="}}",
        sources=_sources({"db": client}),
        descriptor_dir=Path("/descriptor"),
        data_source_len={("variable", "db", None): 1},
    )
    pagination = DataSourcePagination(skip=0, limit=1)
    interpolate = Mock(return_value="SELECT rendered")
    query = Mock(return_value=[{"id": 1}])
    monkeypatch.setattr(io_exporter_routing, "is_database_client", lambda _: True)
    monkeypatch.setattr(io_variable_sources, "is_database_client", lambda _: True)
    monkeypatch.setattr(variable_sources, "interpolate_variables", interpolate)
    monkeypatch.setattr(io_variable_sources, "database_get_by_page_with_query", query)
    monkeypatch.setattr(io_variable_sources, "database_count_query_length", lambda *_: 1)

    selector = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="db",
        selector="SELECT {{setup_value}}",
        iteration_selector=None,
        separator=None,
        variable_prefix=None,
        where=None,
        columns=None,
        variable_suffix=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        cyclic=False,
        is_global_variable=False,
        full_name="variable",
        name="variable",
        source_entity=None,
        type=None,
        weight_column=None,
        blank_selector_attribute=None,
    )
    plan = variable_sources.plan_variable_source(context, selector, pagination, force_full_pool=False)

    assert plan.kind is variable_sources.VariableSourcePlanKind.ITERATOR
    interpolate.assert_called_once_with(context, "SELECT {{setup_value}}", "{{", "}}")
    query.assert_called_once_with(client, "SELECT rendered", pagination)

    interpolate.reset_mock()
    query.reset_mock()
    iteration = SimpleNamespace(**{**selector.__dict__, "selector": None, "iteration_selector": "SELECT {{row_id}}"})
    plan = variable_sources.plan_variable_source(context, iteration, pagination, force_full_pool=False)

    assert plan.kind is variable_sources.VariableSourcePlanKind.ITERATION_SELECTOR
    interpolate.assert_not_called()
    query.assert_not_called()

    row_context = SimpleNamespace(root=context)
    rows = variable_sources.load_variable_iteration_selector(
        row_context, iteration, plan.selector, plan.prefix, plan.suffix
    )
    assert list(rows) == [{"id": 1}]
    interpolate.assert_called_once_with(row_context, "SELECT {{row_id}}", "{{", "}}")
    query.assert_called_once_with(client, "SELECT rendered")


def test_invalid_variable_selector_rejects_before_interpolation_or_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interpolate = Mock()
    query = Mock()
    context = SimpleNamespace(
        default_separator="|",
        default_variable_prefix="{{",
        default_variable_suffix="}}",
        sources=_sources(),
    )
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="not-a-client",
        selector="SELECT {{value}}",
        iteration_selector=None,
        separator=None,
        variable_prefix=None,
        where=None,
        columns=None,
        variable_suffix=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        cyclic=False,
        is_global_variable=False,
        full_name="variable",
        name="variable",
    )
    monkeypatch.setattr(variable_sources, "interpolate_variables", interpolate)
    monkeypatch.setattr(io_variable_sources, "database_get_by_page_with_query", query)

    with pytest.raises(ValueError, match="selector.*source.*database"):
        variable_sources.plan_variable_source(
            context, statement, DataSourcePagination(skip=0, limit=1), force_full_pool=False
        )

    interpolate.assert_not_called()
    query.assert_not_called()


def test_variable_source_keeps_empty_and_materialized_pools_distinct(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object()
    context = SimpleNamespace(
        default_separator="|",
        sources=_sources({"db": client}),
        data_source_len={},
        descriptor_dir=Path("/descriptor"),
        stable_distribution_seed=Mock(return_value=7),
    )
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="db",
        selector=None,
        iteration_selector=None,
        separator=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        cyclic=False,
        source_entity="rows",
        type=None,
        name="variable",
        full_name="variable",
        weight_column=None,
        is_global_variable=False,
    )
    monkeypatch.setattr(io_variable_sources, "is_database_client", lambda _: True)
    read = Mock(return_value=[])
    monkeypatch.setattr(io_variable_sources, "database_get_by_page_with_type", read)
    empty = variable_sources.plan_variable_source(
        context, statement, DataSourcePagination(skip=0, limit=2), force_full_pool=False
    )
    assert empty.kind is variable_sources.VariableSourcePlanKind.ITERATOR
    assert empty.data == []
    read.assert_called_once()
    assert read.call_args.args[:2] == (client, "rows")
    assert (read.call_args.args[2].skip, read.call_args.args[2].limit) == (0, 2)

    read.reset_mock()
    materialized = variable_sources.plan_variable_source(
        context, statement, DataSourcePagination(skip=4, limit=2), force_full_pool=True
    )
    assert materialized.kind is variable_sources.VariableSourcePlanKind.STORAGE
    assert materialized.data == []
    read.assert_called_once_with(client, "rows")


def test_variable_cyclic_source_reads_pool_once_and_selects_wrapped_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = object()
    pagination = DataSourcePagination(skip=2, limit=3)
    context = SimpleNamespace(
        default_separator="|",
        sources=_sources({"db": client}),
        data_source_len={},
        descriptor_dir=Path("/descriptor"),
        stable_distribution_seed=Mock(return_value=7),
    )
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="db",
        selector=None,
        iteration_selector=None,
        separator=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        cyclic=True,
        source_entity="rows",
        type=None,
        name="variable",
        full_name="variable",
        weight_column=None,
        is_global_variable=False,
    )
    rows = [{"id": 0}, {"id": 1}, {"id": 2}]
    read = Mock(return_value=rows)
    monkeypatch.setattr(io_variable_sources, "is_database_client", lambda _: True)
    monkeypatch.setattr(io_variable_sources, "database_get_by_page_with_type", read)

    plan = variable_sources.plan_variable_source(context, statement, pagination, force_full_pool=False)

    assert list(plan.data or []) == [{"id": 2}, {"id": 0}, {"id": 1}]
    read.assert_called_once_with(client, "rows")


def test_generate_csv_reads_one_chunk_then_templates_against_root(monkeypatch: pytest.MonkeyPatch) -> None:
    root = _generate_root(default_variable_prefix="<<", default_variable_suffix=">>", sources=_sources())
    context = SimpleNamespace(root=root)
    statement = _generate_source_statement("rows.csv", True, offset=3)
    source_rows = [{"code": "<<value>>"}]
    file_source = Mock(return_value=GenerateSourceRows(source_rows, SourceFileFormat.CSV))
    template = Mock(return_value=[{"code": "expanded"}])
    monkeypatch.setattr(generate_source_router, "read_rows", file_source)
    monkeypatch.setattr(generate_source_router, "evaluate_source_template", template)

    rows, build_from_source = generate_source_router.load_generate_source(
        context, statement, DataSourcePagination(skip=5, limit=5)
    )

    assert rows == [{"code": "expanded"}]
    assert build_from_source is True
    file_source.assert_called_once()
    scope, request = file_source.call_args.args
    assert scope is root.sources
    assert request.source == "rows.csv"
    assert request.descriptor_dir == Path("/descriptor")
    assert request.name == "products"
    assert request.separator == "|"
    assert request.declaration.offset == 3
    assert request.page is not None and (request.page.skip, request.page.limit) == (5, 5)
    template.assert_called_once()
    template_context, template_rows, prefix, suffix = template.call_args.args
    assert template_context is root
    assert template_rows is source_rows
    assert (prefix, suffix) == ("<<", ">>")


@pytest.mark.parametrize(
    "file_format",
    [
        SourceFileFormat.CSV,
        SourceFileFormat.JSON,
        SourceFileFormat.XLSX,
        SourceFileFormat.FIXED_WIDTH,
        SourceFileFormat.XML,
    ],
)
def test_generate_file_source_loads_once_then_selects_the_original_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, file_format: SourceFileFormat
) -> None:
    pool = [{"id": index} for index in range(5)]
    path = tmp_path / f"rows{file_format.value}"
    load = Mock(return_value=pool)
    selection_calls: list[dict[str, object]] = []

    def select(*args: object, **kwargs: object) -> list[dict]:
        bound = signature(select_rows).bind(*args, **kwargs)
        selection_calls.append(bound.arguments)
        return select_rows(*args, **kwargs)

    monkeypatch.setattr(io_source_router, "load_source_rows", load)
    monkeypatch.setattr(io_source_router, "select_rows", select)

    result = io_source_router.read_rows(
        _sources(), _file_request(path.name, tmp_path, "rows", "|", False, 1, 3, 1, None)
    )

    assert result is not None
    assert result.file_format is file_format
    assert result.rows == [pool[2], pool[3]]
    assert result.rows[0] is pool[2]
    separator = "|" if file_format is SourceFileFormat.CSV else ","
    load.assert_called_once_with(path, separator, file_format)
    assert len(selection_calls) == 1
    assert selection_calls[0]["data"] is pool
    pagination = selection_calls[0]["pagination"]
    assert isinstance(pagination, DataSourcePagination)
    assert (pagination.skip, pagination.limit) == (1, 2)
    assert selection_calls[0]["cyclic"] is False
    assert selection_calls[0]["offset"] == 1


@pytest.mark.parametrize(("start_idx", "end_idx"), [(None, None), (2, None), (None, 2)])
def test_generate_file_source_partial_bounds_and_none_cyclic_are_unwindowed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    start_idx: int | None,
    end_idx: int | None,
) -> None:
    pool = [{"id": 0}, {"id": 1}]
    selection_calls: list[dict[str, object]] = []

    def select(*args: object, **kwargs: object) -> list[dict]:
        bound = signature(select_rows).bind(*args, **kwargs)
        selection_calls.append(bound.arguments)
        return select_rows(*args, **kwargs)

    monkeypatch.setattr(io_source_router, "load_source_rows", Mock(return_value=pool))
    monkeypatch.setattr(io_source_router, "select_rows", select)

    result = io_source_router.read_rows(
        _sources(), _file_request("rows.csv", tmp_path, "rows", "|", None, start_idx, end_idx, 0, None)
    )

    assert result is not None
    assert result.rows[0] is pool[0]
    assert len(selection_calls) == 1
    assert selection_calls[0]["pagination"] is None
    assert selection_calls[0]["cyclic"] is False
    assert selection_calls[0]["offset"] == 0


def test_generate_file_source_cyclic_window_deepcopies_wrapped_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pool = [{"id": 0, "nested": {"value": "original"}}, {"id": 1}]
    monkeypatch.setattr(io_source_router, "load_source_rows", Mock(return_value=pool))

    result = io_source_router.read_rows(
        _sources(), _file_request("rows.json", tmp_path, "rows", "|", True, 0, 3, 0, None)
    )

    assert result is not None
    assert [row["id"] for row in result.rows] == [0, 1, 0]
    assert result.rows[0] is not pool[0]
    assert result.rows[2] is not result.rows[0]
    result.rows[2]["nested"]["value"] = "changed"
    assert result.rows[0]["nested"]["value"] == "original"
    assert pool[0]["nested"]["value"] == "original"


def test_generate_file_io_preserves_weighted_suffix_fallbacks(tmp_path: Path) -> None:
    headered_weight = tmp_path / "values.wgt.csv"
    headered_weight.write_text("value|weight\ntrue|80\nfalse|20\n", encoding="utf-8")
    weighted_entity = tmp_path / "entities.wgt.ent.csv"
    weighted_entity.write_text("id,name,weight\n1,Cheap,80\n2,Expensive,20\n", encoding="utf-8")
    headerless_weight = tmp_path / "headerless.wgt.csv"
    headerless_weight.write_text("true|80\nfalse|20\n", encoding="utf-8")

    assert weighted_csv_has_header(headered_weight, "|") is True
    assert weighted_csv_has_header(headerless_weight, "|") is False

    weighted_rows = io_source_router.read_rows(
        _sources(), _file_request(headered_weight.name, tmp_path, "values", "|", False, None, None, 0, None)
    )
    entity_rows = io_source_router.read_rows(
        _sources(), _file_request(weighted_entity.name, tmp_path, "entities", ",", False, None, None, 0, None)
    )

    assert weighted_rows is not None
    assert weighted_rows.rows == [{"value": "true", "weight": "80"}, {"value": "false", "weight": "20"}]
    assert entity_rows is not None
    assert entity_rows.rows == [
        {"id": "1", "name": "Cheap", "weight": "80"},
        {"id": "2", "name": "Expensive", "weight": "20"},
    ]
    with pytest.raises(ValueError, match="headerless weighted"):
        io_source_router.read_rows(
            _sources(), _file_request(headerless_weight.name, tmp_path, "headerless", "|", False, None, None, 0, None)
        )


def test_generate_dbunit_file_uses_name_fallback_and_offset(tmp_path: Path) -> None:
    descriptor = tmp_path / "rows.dbunit.xml"
    descriptor.write_text("<dataset><rows id='1'/><rows id='2'/><rows id='3'/></dataset>", encoding="utf-8")

    result = io_source_router.read_rows(
        _sources(), _file_request(descriptor.name, tmp_path, "rows", "|", False, 0, 1, 1, None)
    )

    assert result is not None
    assert result.rows == [{"id": "2"}]


def test_generate_file_source_precedes_memstore(monkeypatch: pytest.MonkeyPatch) -> None:
    root = _generate_root(
        memstore_manager=Mock(),
        sources=_sources(lookup=Mock(side_effect=AssertionError("file must bypass memstore"))),
    )
    monkeypatch.setattr(io_source_router, "load_source_rows", Mock(return_value=[{"id": 1}]))

    rows, build_from_source = generate_source_router.load_generate_source(
        SimpleNamespace(root=root), _generate_source_statement("rows.json"), None
    )

    assert rows == [{"id": 1}]
    assert build_from_source is True
    root.sources.memstores.assert_not_called()


def test_generate_json_template_failure_keeps_loaded_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    root = _generate_root(sources=_sources())
    context = SimpleNamespace(root=root)
    statement = _generate_source_statement("rows.json", True)
    rows = [{"name": "{{ missing }}"}]
    monkeypatch.setattr(
        generate_source_router,
        "read_rows",
        Mock(return_value=GenerateSourceRows(rows, SourceFileFormat.JSON)),
    )
    template = Mock(side_effect=[[{"name": "Ada"}], ValueError("missing template value")])
    monkeypatch.setattr(generate_source_router, "evaluate_source_template", template)

    result, build_from_source = generate_source_router.load_generate_source(context, statement, None)
    failed_result, failed_build = generate_source_router.load_generate_source(context, statement, None)

    assert result == [{"name": "Ada"}]
    assert build_from_source is True
    assert failed_result == rows
    assert failed_build is True
    assert template.call_args_list == [call(root, rows, "{{", "}}"), call(root, rows, "{{", "}}")]


def test_generate_xml_template_evaluates_against_context(monkeypatch: pytest.MonkeyPatch) -> None:
    root = _generate_root(sources=_sources())
    context = SimpleNamespace(root=root)
    statement = _generate_source_statement("rows.xml", True)
    rows = [{"name": "{{ product_name }}"}]
    monkeypatch.setattr(
        generate_source_router,
        "read_rows",
        Mock(return_value=GenerateSourceRows(rows, SourceFileFormat.XML)),
    )
    template = Mock(return_value={"name": "Example"})
    monkeypatch.setattr(generate_source_router, "evaluate_source_template", template)

    result, build_from_source = generate_source_router.load_generate_source(context, statement, None)

    assert result == [{"name": "Example"}]
    assert build_from_source is True
    template.assert_called_once_with(context, rows, "{{", "}}")


def test_nested_key_requires_a_string_source_expression_before_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    context = SimpleNamespace(evaluate_python_expression=Mock(return_value=7), root=SimpleNamespace())
    statement = SimpleNamespace(source_tag=None, source_line=None, source="{source_id}", name="items", type="list")
    source_format = Mock()
    monkeypatch.setattr(nested_source_router, "read_nested", source_format)

    with pytest.raises(ValueError, match="NestedKey source expression must evaluate to a string"):
        nested_source_router.load_nested_key_source(context, statement)

    context.evaluate_python_expression.assert_called_once_with("source_id")
    source_format.assert_not_called()


@pytest.mark.parametrize(
    "source",
    ["items.csv", "items.json"],
)
def test_nested_key_file_sources_bypass_memstore(monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    root = SimpleNamespace(descriptor_dir=Path("/descriptor"), default_separator="|", sources=_sources(lookup=Mock()))
    root.sources.memstores.side_effect = AssertionError("file sources must bypass memstore")
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source=source,
        type="list",
        source_entity="items",
        name="items",
        separator=None,
        cyclic=False,
    )
    read = Mock(return_value=[])
    monkeypatch.setattr(io_source_router.FileUtil, "read_csv_to_dict_list", read)
    monkeypatch.setattr(io_source_router.FileUtil, "read_json_to_list", read)

    assert nested_source_router.load_nested_key_source(context, statement) == []
    read.assert_called_once()


def test_nested_key_dict_with_unknown_source_never_inspects_memstore() -> None:
    root = SimpleNamespace(descriptor_dir=Path("/descriptor"), default_separator="|", sources=_sources(lookup=Mock()))
    root.sources.memstores.side_effect = AssertionError("dict sources must bypass memstore")
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="items.unknown",
        type="dict",
        source_entity="items",
        name="items",
        separator=None,
        cyclic=False,
    )

    with pytest.raises(ValueError, match="dict.*does not support format"):
        nested_source_router.load_nested_key_source(context, statement)


def test_nested_key_templates_before_distribution_seed_and_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    timeline = Mock()
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_variable_prefix="{{",
        default_variable_suffix="}}",
        get_distribution_seed=timeline.seed,
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_script=True,
        variable_prefix=None,
        where=None,
        columns=None,
        variable_suffix=None,
        name="items",
        cyclic=False,
        distribution=SourceDistribution.RANDOM,
    )
    rows = [{"v": "{{value}}"}]
    templated = [{"v": "expanded"}]
    selected = [{"v": "selected"}]
    timeline.template.return_value = templated
    timeline.distribute.return_value = selected
    monkeypatch.setattr(nested_source_router, "evaluate_source_template", timeline.template)
    monkeypatch.setattr(nested_source_router, "get_distributed_data", timeline.distribute)

    assert nested_source_router.finalize_nested_key_source(context, statement, rows) == selected
    assert timeline.mock_calls == [
        call.template(context, rows, "{{", "}}"),
        call.seed(),
        call.distribute(templated, None, False, timeline.seed.return_value, SourceDistribution.RANDOM),
    ]


def test_chunk_random_source_loads_once_per_chunk_with_one_stable_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_separator="|",
        stable_distribution_seed=Mock(return_value=17),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=None),
        separator=None,
        distribution=SourceDistribution.RANDOM,
        unique=False,
        full_name="products",
        name="products",
        cyclic=False,
    )
    load = Mock(return_value=([{"id": index} for index in range(8)], True))
    distribute = Mock(return_value=[{"id": index} for index in range(10, 14)])
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", load)
    monkeypatch.setattr(chunk_source_reader, "get_distributed_data", distribute)

    reader = ChunkSourceReader(context, statement, chunk_start=10, chunk_end=14)
    assert reader.read_page(10, 12) == ([{"id": 10}, {"id": 11}], True)
    assert reader.read_page(12, 14) == ([{"id": 12}, {"id": 13}], True)

    load.assert_called_once_with(context, statement, None)
    root.stable_distribution_seed.assert_called_once_with("products")
    distribute.assert_called_once()

    ChunkSourceReader(context, statement, chunk_start=14, chunk_end=16).read_page(14, 16)
    assert load.call_count == 2
    assert root.stable_distribution_seed.call_count == 2


def test_chunk_scripted_source_reads_each_page_without_stable_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_separator="|",
        stable_distribution_seed=Mock(),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=True),
        separator=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        full_name="products",
        name="products",
        cyclic=False,
        where=None,
    )
    load = Mock(side_effect=[([{"id": 0}], True), ([{"id": 1}], True)])
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", load)

    reader = ChunkSourceReader(context, statement, chunk_start=0, chunk_end=2)
    assert reader.read_page(0, 1) == ([{"id": 0}], True)
    assert reader.read_page(1, 2) == ([{"id": 1}], True)

    assert [(call.args[2].skip, call.args[2].limit) for call in load.call_args_list] == [(0, 1), (1, 1)]
    root.stable_distribution_seed.assert_not_called()


@pytest.mark.parametrize(("where", "cyclic"), [(None, False), (None, True), ("True", False), ("True", True)])
def test_chunk_ordered_file_requests_one_io_window_without_drawing_a_seed(
    monkeypatch: pytest.MonkeyPatch, where: str | None, cyclic: bool
) -> None:
    """A where= read loads the kept rows once per chunk (not once per page), keeps file order and draws no seed."""
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit), default_separator="|", stable_distribution_seed=Mock()
    )
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.ent.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=None),
        separator=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        full_name="products",
        name="products",
        cyclic=cyclic,
        where=where,
    )
    pool = [{"id": 0}, {"id": 1}, {"id": 2}]
    load = Mock(return_value=(pool if cyclic else pool[1:], True))
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", load)

    reader = ChunkSourceReader(SimpleNamespace(root=root), statement, chunk_start=1, chunk_end=5 if cyclic else 3)
    pages = [reader.read_page(1, 2)[0], reader.read_page(2, 3)[0]]
    if cyclic:
        pages.append(reader.read_page(3, 5)[0])

    assert pages == ([[{"id": 1}], [{"id": 2}], [{"id": 0}, {"id": 1}]] if cyclic else [[{"id": 1}], [{"id": 2}]])
    assert load.call_count == 1
    window = load.call_args.args[2]
    if cyclic:
        assert window is None
        pages[0][0]["id"] = 10
        assert pages[2][1]["id"] == pool[1]["id"] == 1
    else:
        assert (window.skip, window.limit) == (1, 2)
    root.stable_distribution_seed.assert_not_called()


def test_chunk_cumulated_source_loads_once_and_slices_the_chunk_window(monkeypatch: pytest.MonkeyPatch) -> None:
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_separator="|",
        stable_distribution_seed=Mock(return_value=23),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=None),
        separator=None,
        distribution=SourceDistribution.CUMULATED,
        unique=False,
        full_name="products",
        name="products",
        cyclic=True,
    )
    amount = Decimal("1.25")
    nested = {"tags": ["native", None]}
    pool = [{"id": index, "amount": amount, "nested": nested} for index in range(5)]
    selected = pool[:4]
    load = Mock(return_value=(pool, True))
    distribute = Mock(return_value=selected)
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", load)
    monkeypatch.setattr(chunk_source_reader, "get_distributed_data", distribute)

    reader = ChunkSourceReader(context, statement, chunk_start=6, chunk_end=10)
    first_page, build_from_source = reader.read_page(6, 8)
    assert first_page == selected[:2]
    assert build_from_source is True
    assert first_page is not selected
    assert first_page[0] is pool[0]
    assert first_page[0]["amount"] is amount
    assert first_page[0]["nested"] is nested
    repeated_page, _ = reader.read_page(6, 8)
    assert repeated_page is not first_page
    assert repeated_page[0] is first_page[0]
    assert reader.read_page(8, 10) == (selected[2:], True)

    load.assert_called_once_with(context, statement, None)
    root.stable_distribution_seed.assert_called_once_with("products")
    distribute.assert_called_once()
    selected_pool, pagination, cyclic, seed, distribution = distribute.call_args.args
    assert selected_pool is pool
    assert (pagination.skip, pagination.limit) == (6, 4)
    assert (cyclic, seed, distribution) == (True, 23, SourceDistribution.CUMULATED)


def test_chunk_unique_selection_overrides_distribution_and_retains_build_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_separator="|",
        stable_distribution_seed=Mock(return_value=5),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=None),
        separator=None,
        distribution=SourceDistribution.RANDOM,
        unique=True,
        full_name="products",
        name="products",
        cyclic=False,
    )
    pool = [{"id": index} for index in range(4)]
    load = Mock(return_value=(pool, False))
    distribute = Mock()
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", load)
    monkeypatch.setattr(chunk_source_reader, "get_distributed_data", distribute)

    reader = ChunkSourceReader(context, statement, chunk_start=1, chunk_end=3)
    first = reader.read_page(1, 2)
    second = reader.read_page(2, 3)

    assert first == ([{"id": 1}], False)
    assert second == ([{"id": 3}], False)
    load.assert_called_once()
    root.stable_distribution_seed.assert_called_once_with("products")
    distribute.assert_not_called()


def test_chunk_unique_selection_fails_when_distinct_pool_is_too_small(monkeypatch: pytest.MonkeyPatch) -> None:
    root = SimpleNamespace(
        source_scripted=lambda explicit: bool(explicit),
        default_separator="|",
        stable_distribution_seed=Mock(return_value=5),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="rows.csv",
        file_format=SourceFileFormat.CSV,
        source_declaration=SimpleNamespace(source_scripted=None),
        separator=None,
        distribution=SourceDistribution.RANDOM,
        unique=True,
        full_name="products",
        name="products",
        cyclic=False,
    )
    monkeypatch.setattr(chunk_source_reader, "load_generate_source", Mock(return_value=([{"id": 1}], True)))

    reader = ChunkSourceReader(context, statement, chunk_start=0, chunk_end=2)
    with pytest.raises(ValueError, match="Cannot generate 2 unique values.*only 1 distinct available"):
        reader.read_page(0, 2)


def test_generate_prefers_memstore_while_variable_prefers_client_for_same_source_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source_id = "shared"

    class RawMemstore:
        def get_data_len_by_type(self, product_type: str) -> int:
            assert product_type == "rows"
            return 1

        def get_data_by_type(self, product_type: str) -> list[dict[str, str]]:
            assert product_type == "rows"
            return [{"id": "memstore"}]

    memstore = RawMemstore()
    lookup = Mock(return_value=memstore)
    io_memstore_read = Mock(return_value=[{"id": "memstore"}])
    monkeypatch.setattr(
        io_source_router,
        "_read_generate_memstore_source",
        io_memstore_read,
        raising=False,
    )
    client = Mock(spec=RdbmsClient)
    client.count_table_length.return_value = 5
    root = _generate_root(sources=_sources({source_id: client}, lookup=lookup))
    generate_context = SimpleNamespace(root=root)
    generate = _generate_source_statement(source_id, source_entity="rows")

    pagination = DataSourcePagination(skip=0, limit=1)
    rows, _ = generate_source_router.load_generate_source(generate_context, generate, pagination)
    assert rows == [{"id": "memstore"}]
    io_memstore_read.assert_called_once_with(memstore, "rows", pagination, False)

    database_rows = Mock(return_value=[{"id": "client"}])
    monkeypatch.setattr(io_variable_sources, "is_database_client", lambda value: value is client)
    monkeypatch.setattr(io_variable_sources, "database_get_by_page_with_type", database_rows)
    variable_context = SimpleNamespace(
        default_separator="|",
        descriptor_dir=root.descriptor_dir,
        sources=root.sources,
    )
    variable = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source=source_id,
        selector=None,
        iteration_selector=None,
        separator=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        cyclic=False,
        source_entity="rows",
        type=None,
        name="variable",
        weight_column=None,
    )

    plan = variable_sources.plan_variable_source(
        variable_context, variable, DataSourcePagination(skip=0, limit=1), force_full_pool=False
    )
    assert plan.kind is variable_sources.VariableSourcePlanKind.ITERATOR
    assert list(plan.data or []) == [{"id": "client"}]
    database_rows.assert_called_once()
    queried_client, product_type, pagination = database_rows.call_args.args
    assert (queried_client, product_type, pagination.skip, pagination.limit) == (client, "rows", 0, 1)
    lookup.assert_called_once_with(source_id)

    for element, expected in (("generate", 1), ("variable", 5), ("nestedKey", 1)):
        request = _file_request(source_id, root.descriptor_dir, "consumer", "|", False, None, None, 0, "rows")
        if element != "generate":
            request = CountSourceRequest(
                source=source_id,
                diagnostic_name="outer.consumer",
                descriptor_dir=root.descriptor_dir,
                element=element,
                source_type=None,
                source_entity="rows",
                name="consumer",
                separator=None,
                default_separator="|",
                selector=None,
                iteration_selector=None,
            )
        assert count_source(request, root.sources) == expected
    client.count_table_length.assert_called_once_with("rows")


@pytest.mark.parametrize(
    ("targets", "expected"),
    [({"mongo.upsert"}, [{}]), ({"mongo.delete"}, [])],
)
def test_empty_mongodb_generate_source_only_falls_back_for_upsert(
    monkeypatch: pytest.MonkeyPatch, targets: set[str], expected: list[dict]
) -> None:
    mongo = object()
    query = Mock(return_value=[])
    monkeypatch.setattr(io_source_router, "is_mongodb_client", lambda value: value is mongo)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_query", query)

    rows = io_source_router._read_generate_database_source(
        mongo, "{}", "products", None, DataSourcePagination(skip=0, limit=1), "mongo.upsert" in targets
    )

    assert rows == expected
    query.assert_called_once()
    queried_client, selector, pagination = query.call_args.args
    assert (queried_client, selector, pagination.skip, pagination.limit) == (mongo, "{}", 0, 1)


@pytest.mark.parametrize(
    ("is_mongo", "selector", "entity", "collection", "expected_query", "expected_entity"),
    [
        (False, "select * from rows", "rows", None, "select * from rows", None),
        (False, None, "rows", None, None, "rows"),
        (True, "{}", "rows", "rows", "{}", None),
        (True, None, "rows", "rows", None, "rows"),
    ],
)
def test_generate_database_io_uses_resolved_selector_or_entity_and_page(
    monkeypatch: pytest.MonkeyPatch,
    is_mongo: bool,
    selector: str | None,
    entity: str,
    collection: str | None,
    expected_query: str | None,
    expected_entity: str | None,
) -> None:
    client = object()
    amount = Decimal("1.25")
    nested = {"tags": ["native", None]}
    source_rows = [{"id": 1, "amount": amount, "nested": nested}, {"id": 2, "amount": None}]
    query = Mock(return_value=source_rows)
    entity_read = Mock(return_value=source_rows)
    monkeypatch.setattr(io_source_router, "is_mongodb_client", lambda _: is_mongo)
    monkeypatch.setattr(io_source_router, "is_rdbms_client", lambda _: not is_mongo)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_query", query)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_type", entity_read)
    pagination = DataSourcePagination(skip=3, limit=2)

    rows = io_source_router._read_generate_database_source(client, selector, entity, collection, pagination, False)

    assert rows is source_rows
    assert rows[0] is source_rows[0]
    assert rows[0]["amount"] is amount
    assert rows[0]["nested"] is nested
    if expected_query is not None:
        query.assert_called_once_with(client, expected_query, pagination)
        entity_read.assert_not_called()
    else:
        query.assert_not_called()
        entity_read.assert_called_once_with(client, expected_entity, pagination)


def _generate_source_statement(source: str = "source", source_scripted: bool | None = None, **overrides: object):
    declaration = _declaration(
        overrides.pop("source_entity", None),
        overrides.pop("offset", 0),
        columns=overrides.pop("columns", None),
        selector=overrides.pop("selector", None),
        source_scripted=source_scripted,
    )
    values: dict[str, object] = {
        "source_tag": None,
        "source_line": None,
        "variable_prefix": None,
        "variable_suffix": None,
        "cyclic": False,
        "full_name": "products",
        "name": "products",
        "targets": set(),
        "source": source,
        "source_declaration": declaration,
        "weighted_entity_problem": lambda: None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _generate_root(**fields: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "descriptor_dir": Path("/descriptor"),
        "default_separator": "|",
        "default_variable_prefix": "{{",
        "default_variable_suffix": "}}",
        "source_scripted": lambda explicit: bool(explicit),
    }
    values.update(fields)
    return SimpleNamespace(**values)


def _generate_source_context(source: str, client: object | None, memstore: Mock | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        root=_generate_root(sources=_sources({source: client} if client is not None else {}, memstore))
    )


@pytest.mark.parametrize(
    ("cyclic", "expected_cyclic", "expected_ids"),
    [(None, False, [2]), (False, False, [2]), (True, True, [2, 1, 2, 1])],
)
def test_generate_memstore_normalizes_cyclic_and_keeps_expected_row_ownership(
    monkeypatch: pytest.MonkeyPatch, cyclic: bool | None, expected_cyclic: bool, expected_ids: list[int]
) -> None:
    stored_rows = [
        {"id": 1, "nested": {"value": "first"}},
        {"id": 2, "nested": {"value": "second"}},
    ]
    real_memstore = Memstore("source")
    real_memstore.consume(("rows", stored_rows))
    memstore = Mock(wraps=real_memstore)
    context = _generate_source_context("source", None, memstore)
    pagination = DataSourcePagination(skip=1, limit=4)
    select_rows = Mock(wraps=io_source_router.select_rows)
    monkeypatch.setattr(io_source_router, "select_rows", select_rows)

    rows, build_from_source = generate_source_router.load_generate_source(
        context, _generate_source_statement(cyclic=cyclic, source_entity="rows"), pagination
    )

    memstore.get_data_by_type.assert_called_once_with("rows")
    select_rows.assert_called_once_with(stored_rows, pagination, expected_cyclic)
    assert select_rows.call_args.args[2] is expected_cyclic
    assert build_from_source is True
    assert [row["id"] for row in rows] == expected_ids
    if cyclic:
        assert all(row is not stored_rows[row["id"] - 1] for row in rows)
        assert len({id(row) for row in rows}) == len(rows)
        rows[0]["nested"]["value"] = "changed"
        assert rows[2]["nested"]["value"] == "second"
        assert stored_rows[1]["nested"]["value"] == "second"
    else:
        assert rows[0] is stored_rows[1]
    assert stored_rows == [
        {"id": 1, "nested": {"value": "first"}},
        {"id": 2, "nested": {"value": "second"}},
    ]


def test_generate_mongodb_requires_selector_or_collection_before_access(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client = object()
    query = Mock()
    collection_read = Mock()
    monkeypatch.setattr(io_source_router, "is_mongodb_client", lambda value: value is client)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_query", query)
    monkeypatch.setattr(io_source_router, "database_get_by_page_with_type", collection_read)

    with pytest.raises(
        ValueError, match="^MongoDB source requires at least attribute 'sourceEntity', 'type' or 'selector'$"
    ):
        io_source_router._read_generate_database_source(
            client, None, "products", None, DataSourcePagination(skip=0, limit=1), False
        )

    monkeypatch.setattr(io_source_router, "is_database_client", lambda value: value is client)
    collection_count = Mock()
    monkeypatch.setattr(io_source_router, "database_count_table_length", collection_count)
    request = _file_request("mongo", tmp_path, "products", ",", False, None, None, 0, None)
    scope = open_sources("task", lambda _name: None, {"mongo": client})
    with pytest.raises(
        ValueError, match="^MongoDB source requires at least attribute 'type', 'selector' or 'iterationSelector'$"
    ):
        count_source(request, scope)

    query.assert_not_called()
    collection_read.assert_not_called()
    collection_count.assert_not_called()


def test_generate_database_io_rejects_unsupported_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(io_source_router, "is_mongodb_client", lambda _: False)
    monkeypatch.setattr(io_source_router, "is_rdbms_client", lambda _: False)

    with pytest.raises(ValueError, match="Cannot load data from client: object"):
        io_source_router._read_generate_database_source(object(), None, "rows", None, None, False)


@pytest.mark.parametrize(("target", "has_upsert_target"), [("mongo.upsert", True), ("mongo.delete", False)])
def test_generate_passes_mongodb_upsert_target_to_io(
    monkeypatch: pytest.MonkeyPatch, target: str, has_upsert_target: bool
) -> None:
    client = object()
    context = _generate_source_context("mongo", client)
    statement = _generate_source_statement("mongo", source_entity="rows", targets={target})
    database_read = Mock(return_value=[])
    monkeypatch.setattr(io_source_router, "_read_generate_database_source", database_read)
    monkeypatch.setattr(io_exporter_routing, "is_mongodb_client", lambda value: value is client)

    rows, _ = generate_source_router.load_generate_source(context, statement, DataSourcePagination(skip=0, limit=1))

    assert rows == []
    assert database_read.call_args.args[-1] is has_upsert_target


@pytest.mark.parametrize("source_kind", ["memstore", "rdbms", "mongodb"])
def test_generate_unsupported_offset_fails_before_source_read(
    monkeypatch: pytest.MonkeyPatch, source_kind: str
) -> None:
    source = "source"
    client = object() if source_kind != "memstore" else None
    memstore = Mock() if source_kind == "memstore" else None
    context = _generate_source_context(source, client, memstore)
    database_read = Mock()
    monkeypatch.setattr(io_source_router, "_read_generate_database_source", database_read)

    with pytest.raises(ValueError, match="offset= is only supported"):
        generate_source_router.load_generate_source(
            context,
            _generate_source_statement(source, offset=1, selector="{}", source_entity="rows"),
            DataSourcePagination(skip=0, limit=1),
        )

    database_read.assert_not_called()
    if memstore is not None:
        memstore.get_data_by_type.assert_not_called()


def test_chunk_source_reader_delegates_database_page_to_generate_source(monkeypatch: pytest.MonkeyPatch) -> None:
    client = object()
    context = _generate_source_context("db", client)
    statement = _generate_source_statement(
        "db",
        selector="select 7",
        file_format=None,
        distribution=SourceDistribution.ORDERED,
        unique=False,
        where=None,
    )
    query = Mock(return_value=[{"id": 7}])
    monkeypatch.setattr(io_source_router, "_read_generate_database_source", query)

    rows, build_from_source = ChunkSourceReader(context, statement, 0, 4).read_page(2, 4)

    assert rows == [{"id": 7}]
    assert build_from_source is True
    actual = query.call_args.args
    assert actual[:4] == (client, "select 7", "products", None)
    assert (actual[4].skip, actual[4].limit) == (2, 2)
    assert actual[5:] == (False,)


class _VariableQueryClient(DatabaseClient):
    def __init__(self, rows: list) -> None:
        super().__init__(None)
        self.calls = Mock()
        self.calls.read.return_value = rows
        self.calls.count.return_value = len(rows)

    def get_by_page_with_query(self, original_query: str, pagination: DataSourcePagination | None = None) -> list:
        return self.calls.read(original_query, pagination)

    def count_query_length(self, query: str) -> int:
        return self.calls.count(query)

    def get_by_page_with_type(self, table_name: str, pagination: DataSourcePagination | None = None) -> list:
        raise AssertionError("query reader must not read a table")

    def count_table_length(self, table_name: str) -> int:
        raise AssertionError("query reader must not count a table")

    def get(self, query: str) -> list:
        raise AssertionError("query reader must use the paginated client operation")


@pytest.mark.parametrize(
    ("full_pool", "cached_length", "page", "cyclic", "expected_ids", "read_page", "same_list"),
    [
        (True, None, (5, 9), True, [1, 2], None, True),
        (False, 2, (0, 2), False, [1, 2], (0, 2), True),
        (False, None, (0, 2), False, [1, 2], (0, 2), True),
        (False, 2, None, False, [1, 2], (0, 2), False),
        (False, None, None, True, [1, 2], (0, 2), False),
        (False, 2, (1, 4), True, [2, 1, 2, 1], (0, 2), False),
        (False, None, (0, 3), True, [1, 2, 1], (0, 2), False),
        (False, 2, (0, 0), False, [], (0, 0), True),
        (False, 2, (0, 0), True, [], (0, 0), True),
    ],
)
def test_variable_query_keeps_native_rows_order_and_ownership(
    full_pool: bool,
    cached_length: int | None,
    page: tuple[int, int] | None,
    cyclic: bool,
    expected_ids: list[int],
    read_page: tuple[int, int] | None,
    same_list: bool,
) -> None:
    amount, day, blob = Decimal("1.25"), date(2026, 10, 10), b"native"
    nested = {"tags": ["native", None]}
    pool = [{"id": index, "amount": amount, "day": day, "blob": blob, "nested": nested} for index in [1, 2]]
    client = _VariableQueryClient(pool)
    if page == (0, 0):
        client.calls.read.return_value = []
    pagination = None if page is None else DataSourcePagination(skip=page[0], limit=page[1])

    rows = io_variable_sources.read_variable_query(
        client,
        "SELECT rendered",
        pagination,
        full_pool=full_pool,
        cached_length=cached_length,
        cyclic=cyclic,
    )

    assert [row["id"] for row in rows] == expected_ids
    expected_calls = [] if full_pool or cached_length is not None else [call.count("SELECT rendered")]
    actual_page = client.calls.read.call_args.args[1]
    assert actual_page is None if read_page is None else (actual_page.skip, actual_page.limit) == read_page
    expected_calls.append(call.read("SELECT rendered", actual_page))
    assert client.calls.mock_calls == expected_calls
    if same_list:
        assert rows is client.calls.read.return_value
        if pagination is not None and not full_pool:
            assert actual_page is pagination
    else:
        assert rows is not pool
    for row in rows:
        assert row["amount"] == amount and isinstance(row["amount"], Decimal)
        assert row["day"] == day and isinstance(row["day"], date)
        assert row["blob"] == blob and isinstance(row["blob"], bytes)
        if cyclic and not same_list:
            assert row is not pool[row["id"] - 1]
            assert row["nested"] is not nested
        else:
            assert row is pool[row["id"] - 1]
            assert row["amount"] is amount and row["day"] is day and row["blob"] is blob
            assert row["nested"] is nested
    if cyclic and not same_list and rows:
        assert len({id(row) for row in rows}) == len(rows)
        assert len({id(row["nested"]) for row in rows}) == len(rows)
        rows[0]["nested"]["tags"].append("changed")
        assert nested == {"tags": ["native", None]}
        assert all(row["nested"] == nested for row in rows[1:])


@pytest.mark.parametrize("cyclic", [False, True])
@pytest.mark.parametrize("page", [None, (0, 0), (3, 4)])
def test_variable_query_empty_pool_stays_empty(cyclic: bool, page: tuple[int, int] | None) -> None:
    client = _VariableQueryClient([])
    pagination = None if page is None else DataSourcePagination(skip=page[0], limit=page[1])
    assert (
        io_variable_sources.read_variable_query(
            client,
            "SELECT empty",
            pagination,
            full_pool=False,
            cached_length=None,
            cyclic=cyclic,
        )
        == []
    )
    assert client.calls.mock_calls[0] == call.count("SELECT empty")
    assert len(client.calls.mock_calls) == 2
    query, actual_page = client.calls.read.call_args.args
    assert query == "SELECT empty"
    expected_page = (0, 0) if page is None or cyclic else page
    assert (actual_page.skip, actual_page.limit) == expected_page


@pytest.mark.parametrize("stage", ["count", "read"])
def test_variable_query_preserves_original_exception_and_order(stage: str) -> None:
    client = _VariableQueryClient([])
    error = RuntimeError("native driver failure")
    failing_operation = client.calls.count if stage == "count" else client.calls.read
    failing_operation.side_effect = error
    page = DataSourcePagination(skip=0, limit=1)
    with pytest.raises(RuntimeError) as raised:
        io_variable_sources.read_variable_query(
            client,
            "SELECT broken",
            page,
            full_pool=False,
            cached_length=None,
            cyclic=False,
        )
    assert raised.value is error
    assert client.calls.mock_calls == (
        [call.count("SELECT broken")]
        if stage == "count"
        else [call.count("SELECT broken"), call.read("SELECT broken", page)]
    )


@pytest.mark.parametrize("full_pool", [False, True])
def test_variable_query_does_not_narrow_custom_scalar_client_at_runtime(full_pool: bool) -> None:
    scalars = [Decimal("2.5"), b"native", None, [1, 2]]
    client = _VariableQueryClient(scalars)
    page = DataSourcePagination(skip=0, limit=4)
    rows = io_variable_sources.read_variable_query(
        client,
        "SELECT custom",
        page,
        full_pool=full_pool,
        cached_length=4,
        cyclic=False,
    )
    assert rows is scalars
    assert all(result is original for result, original in zip(rows, scalars, strict=True))
    assert client.calls.mock_calls == [call.read("SELECT custom", None if full_pool else page)]


@pytest.fixture
def sqlite_client():
    credential = RdbmsConnectionConfig(
        dbms="sqlite",
        database=":memory:",
        host=None,
        port=None,
        user=None,
        password=None,
        db_schema=None,
    )
    client = RdbmsClient(credential)
    engine = create_engine("sqlite://")
    client.engine = engine
    try:
        yield client
    finally:
        engine.dispose()


@pytest.mark.parametrize("full_pool", [False, True])
def test_variable_query_native_sqlite_returns_named_native_cells(sqlite_client, full_pool: bool) -> None:
    rows = io_variable_sources.read_variable_query(
        sqlite_client,
        "SELECT 7 AS chosen_column, x'0061' AS payload, NULL AS missing",
        DataSourcePagination(skip=0, limit=1),
        full_pool=full_pool,
        cached_length=None,
        cyclic=False,
    )
    assert rows == [{"chosen_column": 7, "payload": b"\x00a", "missing": None}]
    assert isinstance(rows, list) and isinstance(rows[0], dict)
    assert isinstance(rows[0]["payload"], bytes)


@pytest.mark.parametrize("query_kind", ["find", "aggregate"])
@pytest.mark.parametrize("page", [None, (1, 1), (0, 0)])
def test_variable_query_mongo_driver_seam_retains_document_shape_and_page(
    monkeypatch: pytest.MonkeyPatch,
    query_kind: str,
    page: tuple[int, int] | None,
) -> None:
    documents = [
        {
            "id": index,
            "amount": Decimal128("1.25"),
            "day": datetime(2026, 10, 10),
            "payload": b"native",
            "nested": {"tags": [None, "native"]},
        }
        for index in range(3)
    ]
    connection = MagicMock()
    connection.__enter__.return_value = connection
    collection = connection["db"]["rows"]
    cursor = MagicMock()
    cursor.skip.return_value = cursor
    cursor.limit.return_value = cursor
    cursor.__iter__.side_effect = lambda: iter(documents if page is None else documents[page[0] : sum(page)])
    collection.find.return_value = cursor
    collection.aggregate.return_value = iter(documents)
    client = MongoDBClient(MongoDBConnectionConfig(host="localhost", port=27017, database="db"))
    monkeypatch.setattr(client, "_create_connection", lambda: connection)
    pagination = None if page is None else DataSourcePagination(skip=page[0], limit=page[1])
    query = (
        "find: 'rows', filter: {}, projection: {id: 1}" if query_kind == "find" else "aggregate: 'rows', pipeline: []"
    )

    rows = io_variable_sources.read_variable_query(
        client,
        query,
        pagination,
        full_pool=page is None,
        cached_length=3,
        cyclic=False,
    )

    expected_ids = list(range(3)) if page is None else list(range(3))[page[0] : sum(page)]
    assert isinstance(rows, list) and [row["id"] for row in rows] == expected_ids
    for row in rows:
        assert isinstance(row, dict) and row["amount"] == Decimal("1.25")
        assert isinstance(row["amount"], Decimal) and isinstance(row["day"], datetime)
        assert row["payload"] == b"native" and row["nested"] == {"tags": [None, "native"]}
    if query_kind == "aggregate":
        collection.aggregate.assert_called_once_with([{"$sort": {"_id": 1}}])
        collection.find.assert_not_called()
        cursor.skip.assert_not_called()
        cursor.limit.assert_not_called()
    elif page == (0, 0):
        collection.find.assert_not_called()
    else:
        collection.find.assert_called_once_with({}, {"id": 1})
        if page is None:
            cursor.skip.assert_not_called()
            cursor.limit.assert_not_called()
        else:
            cursor.skip.assert_called_once_with(page[0])
            cursor.limit.assert_called_once_with(page[1])


@pytest.mark.parametrize("source_kind", ["file", "database", "memstore"])
@pytest.mark.parametrize("full_pool", [False, True])
def test_variable_source_preserves_native_values_and_pool_identity(monkeypatch, source_kind, full_pool):
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    sentinel = object()
    values = [None, 7, Decimal("1.25"), date(2026, 10, 10), b"native", sentinel, {"nested": [sentinel]}]
    read = Mock(return_value=values)
    client = _VariableQueryClient([]) if source_kind in {"file", "database"} else None
    if source_kind == "database":
        monkeypatch.setattr(client, "get_by_page_with_type", read)
    memstore = SimpleNamespace(get_all_data_by_type=read, get_data_by_type=read) if source_kind == "memstore" else None
    monkeypatch.setattr(io_variable_sources.FileUtil, "read_xlsx_to_dict_list", read)
    request = VariableSourceRequest(
        source="native.xlsx" if source_kind == "file" else "native",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="rows",
        source_type=None,
        name="native",
        materialize_full_pool=full_pool,
        cyclic=False,
    )
    page = DataSourcePagination(skip=0, limit=len(values))

    result = read_values(_sources({request.source: client} if client is not None else {}, memstore), request, page)

    assert result is not None
    if full_pool or source_kind == "database":
        assert result is values
    assert all(actual is expected for actual, expected in zip(result, values, strict=True))
    if source_kind == "file":
        read.assert_called_once_with(Path("/descriptor/native.xlsx"))
    elif source_kind == "database":
        read.assert_called_once_with("rows", None if full_pool else page)
    else:
        read.assert_called_once_with("rows")


def test_variable_source_explicit_page_defers_consumption_and_retains_iterator_and_error(monkeypatch):
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    events = []
    sentinel = object()
    error = RuntimeError("native next")

    def values():
        events.append("first")
        yield sentinel
        events.append("error")
        raise error

    original = values()
    monkeypatch.setattr(io_variable_sources.FileUtil, "read_xlsx_to_dict_list", lambda _: original)
    request = VariableSourceRequest(
        source="native.xlsx",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="rows",
        source_type=None,
        name="native",
        materialize_full_pool=False,
        cyclic=False,
    )
    page = DataSourcePagination(skip=0, limit=2)
    selected = read_values(_sources({}, None), request, page)
    assert selected is not None
    selected = iter(selected)
    assert events == []
    assert next(selected) is sentinel
    assert events == ["first"]
    with pytest.raises(RuntimeError) as caught:
        next(selected)
    assert caught.value is error and caught.value.__cause__ is None
    assert events == ["first", "error"]


@pytest.mark.parametrize("stage", ["file", "database", "memstore"])
def test_variable_source_preserves_native_reader_error_identity(monkeypatch, stage):
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    cause = ValueError("native cause")
    error = RuntimeError("native reader")
    error.__cause__ = cause
    read = Mock(side_effect=error)
    client = _VariableQueryClient([]) if stage == "database" else None
    if client is not None:
        monkeypatch.setattr(client, "get_by_page_with_type", read)
    memstore = SimpleNamespace(get_data_by_type=read) if stage == "memstore" else None
    monkeypatch.setattr(io_variable_sources.FileUtil, "read_xlsx_to_dict_list", read)
    request = VariableSourceRequest(
        source="native.xlsx" if stage == "file" else "native",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="rows",
        source_type=None,
        name="native",
        materialize_full_pool=False,
        cyclic=False,
    )
    with pytest.raises(RuntimeError) as caught:
        read_values(
            _sources({request.source: client} if client is not None else {}, memstore),
            request,
            DataSourcePagination(skip=0, limit=1),
        )
    assert caught.value is error and caught.value.__cause__ is cause
    assert caught.value.args == ("native reader",)
    assert read.call_count == 1


def test_variable_source_real_json_retains_scalar_and_nested_list_items(tmp_path):
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    path = tmp_path / "native.json"
    path.write_text('[null, 7, [1, {"nested": [true, "value"]}]]', encoding="utf-8")
    request = VariableSourceRequest(
        source=path.name,
        descriptor_dir=tmp_path,
        separator="|",
        source_entity="rows",
        source_type=None,
        name="native",
        materialize_full_pool=False,
        cyclic=False,
    )
    assert list(read_values(_sources({}, None), request, DataSourcePagination(skip=0, limit=3))) == [
        None,
        7,
        [1, {"nested": [True, "value"]}],
    ]


def test_variable_source_none_missing_memstore_cause_and_unsupported_client():
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    request = VariableSourceRequest(
        source="native",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity=None,
        source_type=None,
        name=None,
        materialize_full_pool=False,
        cyclic=False,
    )
    client = _VariableQueryClient([])
    assert read_values(_sources({request.source: client} if client is not None else {}, None), request, None) is None
    assert client.calls.mock_calls == []
    with pytest.raises(ValueError) as unsupported:
        read_values(_sources({request.source: object()}, None), request, None)
    from datamimic_ce.errors import InvalidSourceError, IssueCode

    assert type(unsupported.value) is InvalidSourceError
    assert unsupported.value.issue_code is IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED
    with pytest.raises(KeyError) as missing:
        read_values(_sources({}, Memstore("native")), request, None)
    assert missing.value.args == ("Data naming 'None' is empty in memstore",)
    assert isinstance(missing.value.__cause__, KeyError) and missing.value.__cause__.args == (None,)


@pytest.mark.parametrize("source_kind", ["file", "memstore"])
def test_variable_source_cyclic_page_keeps_file_repetition_and_memstore_copies(monkeypatch, source_kind):
    from datamimic_ce.engine.io.api import VariableSourceRequest, read_values

    rows = [{"nested": [1]}, {"nested": [2]}]
    read = Mock(return_value=rows)
    monkeypatch.setattr(io_variable_sources.FileUtil, "read_xlsx_to_dict_list", read)
    memstore = SimpleNamespace(get_data_by_type=read) if source_kind == "memstore" else None
    request = VariableSourceRequest(
        source="native.xlsx" if source_kind == "file" else "native",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="rows",
        source_type=None,
        name="native",
        materialize_full_pool=False,
        cyclic=True,
    )
    result = read_values(_sources({}, memstore), request, DataSourcePagination(skip=1, limit=3))
    selected = [next(result) for _ in range(6)] if source_kind == "file" else list(result)
    assert selected[:3] == [rows[1], rows[0], rows[1]]
    if source_kind == "file":
        assert selected[0] is rows[1] and selected[3] is selected[0]
    else:
        assert selected[0] is not rows[1] and selected[0] is not selected[2]
        selected[0]["nested"].append(3)
        assert rows[1] == selected[2] == {"nested": [2]}
    assert read.call_count == 1


@pytest.mark.parametrize(
    ("element", "source_entity", "selector", "iteration_selector", "expected_query"),
    [
        ("variable", None, None, None, None),
        (
            "variable",
            "unused_collection",
            None,
            '{find: "iteration_rows", filter: {}}',
            '{find: "iteration_rows", filter: {}}',
        ),
        ("variable", None, '{find: "selected_rows", filter: {}}', "ignored", '{find: "selected_rows", filter: {}}'),
        ("generate", "explicit_collection", None, None, None),
    ],
)
def test_mongodb_count_and_read_use_the_same_collection_or_query(
    tmp_path: Path,
    element: str,
    source_entity: str | None,
    selector: str | None,
    iteration_selector: str | None,
    expected_query: str | None,
) -> None:
    mongo = Mock(spec=MongoDBClient)
    mongo.count_table_length.return_value = mongo.count_query_length.return_value = 1
    mongo.get_by_page_with_type.return_value = mongo.get_by_page_with_query.return_value = [{"id": 1}]
    scope = _sources({"mongo": mongo})
    count = (
        _file_request("mongo", tmp_path, "rows", ",", False, None, None, 0, source_entity)
        if element == "generate"
        else CountSourceRequest(
            source="mongo",
            diagnostic_name="outer.rows",
            descriptor_dir=tmp_path,
            element=element,
            source_type=None,
            source_entity=source_entity,
            name="rows",
            separator=None,
            default_separator=",",
            selector=selector,
            iteration_selector=iteration_selector,
        )
    )

    assert count_source(count, scope) == 1
    if element == "variable":
        values = io_variable_sources.read_values(
            scope,
            VariableSourceRequest(
                source="mongo",
                descriptor_dir=tmp_path,
                source_entity=source_entity,
                source_type=None,
                name="rows",
                separator=",",
                materialize_full_pool=True,
                cyclic=False,
                selector=selector or iteration_selector,
            ),
            None,
        )
        assert list(values) == [{"id": 1}]
    else:
        request = _file_request("mongo", tmp_path, "rows", ",", False, None, None, 0, source_entity)
        assert io_source_router.read_rows(scope, request).rows == [{"id": 1}]

    if expected_query is not None:
        mongo.count_query_length.assert_called_once_with(expected_query)
        mongo.get_by_page_with_query.assert_called_once_with(expected_query, None)
        mongo.count_table_length.assert_not_called()
    else:
        entity = source_entity or "rows"
        mongo.count_table_length.assert_called_once_with(entity)
        mongo.get_by_page_with_type.assert_called_once()
        assert mongo.get_by_page_with_type.call_args.args[0] == entity
