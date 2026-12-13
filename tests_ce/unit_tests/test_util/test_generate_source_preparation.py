# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""One prepared generate source: counting and reading refuse the same inputs and apply offset once."""

from pathlib import Path
from random import Random
from unittest.mock import Mock

import pytest

from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.statements.generation.generate_statement import GenerateStatement
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    GenerateSourceRequest,
    Memstore,
    SourceAccessCapture,
    count_source,
    get_weighted_data,
    open_sources,
    read_rows,
)
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.runtime.tasks.sources.length import data_source_cache_key, set_data_source_length
from datamimic_ce.errors import InvalidSourceError, IssueCode, TaskConfigError


def _declaration(**fields: object) -> SourceDeclaration:
    values: dict[str, object] = {
        "source_entity": "rows",
        "source_type": None,
        "separator": None,
        "selector": None,
        "script": None,
        "where": None,
        "offset": 0,
        "columns": None,
        "source_scripted": None,
    }
    values.update(fields)
    return SourceDeclaration(**values)  # type: ignore[arg-type]


def _request(source: str, directory: Path, **fields: object) -> GenerateSourceRequest:
    declaration = fields.pop("declaration", _declaration())
    values: dict[str, object] = {
        "declaration": declaration,
        "source": source,
        "descriptor_dir": directory,
        "name": "rows",
        "separator": ",",
        "source_scripted": False,
        "where": None,
        "selector": None,
        "page": None,
        "cyclic": False,
        "targets": set(),
    }
    values.update(fields)
    return GenerateSourceRequest(**values)  # type: ignore[arg-type]


def _scope(*, client: object | None = None, memstore: object | None = None):
    return open_sources("preparation-test", lambda _: memstore, {"db": client} if client is not None else {})


def _refused(request: GenerateSourceRequest, scope, issue: IssueCode) -> None:
    """Count and read must raise the same located error before they touch the source."""
    for operation in (lambda: count_source(request, scope), lambda: read_rows(scope, request)):
        with pytest.raises(InvalidSourceError) as caught:
            operation()
        assert caught.value.issue_code is issue


def test_offset_is_applied_once_by_count_and_read(tmp_path: Path) -> None:
    (tmp_path / "rows.csv").write_text("id\n1\n2\n3\n4\n5\n", encoding="utf-8")
    request = _request("rows.csv", tmp_path, declaration=_declaration(offset=2))
    scope = _scope()

    assert count_source(request, scope) == 3
    assert [row["id"] for row in read_rows(scope, request).rows] == ["3", "4", "5"]


def test_offset_beyond_a_file_counts_zero(tmp_path: Path) -> None:
    (tmp_path / "rows.csv").write_text("id\n1\n", encoding="utf-8")

    assert count_source(_request("rows.csv", tmp_path, declaration=_declaration(offset=3)), _scope()) == 0


def test_offset_on_a_single_row_memstore_is_refused_before_count_and_read(tmp_path: Path) -> None:
    memstore = Mock(spec=Memstore)
    request = _request("mem", tmp_path, declaration=_declaration(offset=1))

    _refused(request, _scope(memstore=memstore), IssueCode.GENERATE_OFFSET_UNSUPPORTED_MEMSTORE)

    memstore.get_data_len_by_type.assert_not_called()
    memstore.get_data_by_type.assert_not_called()


def test_offset_on_a_single_row_database_is_refused_before_count_and_read(tmp_path: Path) -> None:
    client = Mock(spec=RdbmsClient)
    request = _request("db", tmp_path, declaration=_declaration(offset=1))

    _refused(request, _scope(client=client), IssueCode.GENERATE_OFFSET_UNSUPPORTED_DATABASE_CLIENT)

    client.count_table_length.assert_not_called()
    client.get_by_page_with_type.assert_not_called()


@pytest.mark.parametrize("selector", ["", "   "])
def test_blank_selector_is_refused_by_count_and_read(tmp_path: Path, selector: str) -> None:
    client = Mock(spec=RdbmsClient)
    evaluated = Mock(return_value="never")
    request = _request("db", tmp_path, declaration=_declaration(selector=selector), selector=evaluated)

    _refused(request, _scope(client=client), IssueCode.SOURCE_SELECTOR_BLANK)

    evaluated.assert_not_called()
    client.get_by_page_with_query.assert_not_called()
    client.count_query_length.assert_not_called()


@pytest.mark.parametrize(
    "fields",
    [
        {"where": lambda row: True},
        {"declaration": _declaration(columns=("id",))},
        {"declaration": _declaration(columns=())},
    ],
    ids=["where", "columns", "empty_columns"],
)
def test_source_scripted_refuses_row_selection_in_count_and_read(tmp_path: Path, fields: dict[str, object]) -> None:
    (tmp_path / "rows.csv").write_text("id\n1\n", encoding="utf-8")
    request = _request("rows.csv", tmp_path, source_scripted=True, **fields)

    _refused(request, _scope(), IssueCode.GENERATE_ROW_SELECTION_SOURCE_SCRIPTED)


def test_row_selection_on_a_database_is_refused_by_count_and_read(tmp_path: Path) -> None:
    request = _request("db", tmp_path, declaration=_declaration(columns=()))

    _refused(request, _scope(client=Mock(spec=RdbmsClient)), IssueCode.GENERATE_ROW_SELECTION_FILE_ONLY)


def test_unknown_column_is_refused_by_count_and_read(tmp_path: Path) -> None:
    (tmp_path / "rows.csv").write_text("id\n1\n", encoding="utf-8")
    request = _request("rows.csv", tmp_path, declaration=_declaration(columns=("missing",)))

    _refused(request, _scope(), IssueCode.SOURCE_COLUMN_UNKNOWN)


def test_weighted_entity_source_keeps_its_configured_separator(tmp_path: Path) -> None:
    (tmp_path / "rows.wgt.ent.csv").write_text("id|name|weight\n1|Cheap|80\n2|Dear|20\n", encoding="utf-8")
    request = _request("rows.wgt.ent.csv", tmp_path, separator="|")
    scope = _scope()

    assert count_source(request, scope) == 2
    assert read_rows(scope, request).rows == [
        {"id": "1", "name": "Cheap", "weight": "80"},
        {"id": "2", "name": "Dear", "weight": "20"},
    ]


def test_weighted_entity_contract_is_refused_before_a_cached_length_answers() -> None:
    statement = GenerateStatement(GenerateModel(name="rows", source="rows.wgt.ent.csv", count="2"), parent_stmt=None)
    statement._full_name = "rows"
    root = Mock()
    root.data_source_len = {data_source_cache_key(statement): 5}
    context = Mock()
    context.root = root

    with pytest.raises(InvalidSourceError) as caught:
        set_data_source_length(context, statement)

    assert caught.value.issue_code is IssueCode.SOURCE_GENERATE_WEIGHTED_ENTITY_CONTRACT
    assert "weightColumn" in str(caught.value)
    assert caught.value.location is not None and caught.value.location.attribute == "weightColumn"


def test_weighted_entity_source_reports_its_canonical_access_category(tmp_path: Path) -> None:
    (tmp_path / "rows.wgt.ent.csv").write_text("id,weight\n1,1\n", encoding="utf-8")

    with SourceAccessCapture() as capture:
        read_rows(_scope(), _request("rows.wgt.ent.csv", tmp_path))

    assert capture.snapshot() == (("file_weighted_entity_csv", 1),)


def test_get_weighted_data_returns_independent_rows_without_the_weight_column() -> None:
    pool = [{"id": "1", "weight": "1"}]

    drawn = get_weighted_data(pool, "weight", DataSourcePagination(skip=0, limit=3), 11)
    drawn[0]["id"] = "changed"

    assert [row["id"] for row in drawn] == ["changed", "1", "1"]
    assert all("weight" not in row for row in drawn)
    assert pool == [{"id": "1", "weight": "1"}]


def test_get_weighted_data_pages_one_seeded_draw_sequence() -> None:
    pool = [{"id": str(index), "weight": str(index + 1)} for index in range(4)]
    expected = Random(5).choices(pool, weights=[1.0, 2.0, 3.0, 4.0], k=6)

    page = get_weighted_data(pool, "weight", DataSourcePagination(skip=2, limit=4), 5)

    assert page == [{"id": row["id"]} for row in expected[2:]]


@pytest.mark.parametrize(
    ("pool", "issue"),
    [
        ([], IssueCode.TASK_WEIGHTED_ENTITY_EMPTY),
        ([{"id": "1"}], IssueCode.TASK_WEIGHTED_ENTITY_WEIGHT_COLUMN_MISSING),
        ([{"id": "1", "weight": "x"}], IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES),
        ([{"id": "1", "weight": "0"}], IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES),
        ([{"id": "1", "weight": "-1"}, {"id": "2", "weight": "3"}], IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES),
        ([{"id": "1", "weight": "nan"}], IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES),
    ],
)
def test_get_weighted_data_refuses_unusable_pools(pool: list[dict[str, object]], issue: IssueCode) -> None:
    with pytest.raises(TaskConfigError) as caught:
        get_weighted_data(pool, "weight", DataSourcePagination(skip=0, limit=1), 1)

    assert caught.value.issue_code is issue
