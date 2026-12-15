# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Runtime length classification must consume the central source-suffix fact."""

from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from xml.parsers.expat import ExpatError

import pytest

from datamimic_ce.engine.dsl.api import GenerateStatement
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.statements.values.structured.nested_key_statement import NestedKeyStatement
from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceDeclaration,
    SourceFileFormat,
    source_capabilities,
)
from datamimic_ce.engine.io.api import open_sources
from datamimic_ce.engine.io.data_sources import router as io_source_router
from datamimic_ce.engine.io.files.readers import FileUtil, load_source_rows
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.sources.length import data_source_cache_key, set_data_source_length
from datamimic_ce.errors import InvalidSourceError, IssueCode


def _context() -> tuple[Mock, Mock]:
    root = Mock()
    root.data_source_len = {}
    root.descriptor_dir = Path("/descriptor")
    root.default_separator = "|"
    root.sources = open_sources("length-test", lambda _: None, {})
    root.source_scripted.return_value = False
    context = Mock()
    context.root = root
    return context, root


def _statement(
    statement_type: type[GenerateStatement | VariableStatement | NestedKeyStatement],
    source: str,
    source_type: str,
) -> GenerateStatement | VariableStatement | NestedKeyStatement:
    statement = (
        GenerateStatement(GenerateModel(name="consumer", count="1"), None)
        if statement_type is GenerateStatement
        else object.__new__(statement_type)
    )
    statement._full_name = "consumer"
    statement._name = "consumer"
    statement._source = source
    statement.source_line = None
    statement.source_tag = None
    if isinstance(statement, GenerateStatement | VariableStatement):
        statement._variable_prefix = None
        statement._variable_suffix = None
    if not isinstance(statement, GenerateStatement):
        statement._source_entity = "rows"
        statement._type = source_type
        statement._separator = None
    if isinstance(statement, VariableStatement):
        statement._selector = None
    if isinstance(statement, VariableStatement):
        statement._iteration_selector = None
        statement._weight_column = None
    if isinstance(statement, GenerateStatement):
        statement._source_declaration = SourceDeclaration(
            source_entity="rows",
            source_type=source_type,
            separator=None,
            selector=None,
            script=None,
            where=None,
            offset=0,
            columns=None,
            source_scripted=None,
        )
        statement._weight_column = None
        statement._cyclic = None
        statement._count = None
    return statement


def _weighted_generate(statement: GenerateStatement) -> None:
    """Satisfy the weighted-entity contract that every generate of a .wgt.ent.csv source meets."""
    statement._weight_column = "weight"
    statement._count = "2"
    statement._distribution = SourceDistribution.RANDOM
    statement._unique = None


_LENGTH_SOURCE_CASES = tuple(
    (capability.element, capability.source_type, file_format)
    for capability in source_capabilities()
    if capability.element in {"generate", "iterate", "variable", "nestedKey"}
    for file_format in capability.file_formats
)


@pytest.mark.parametrize(("element", "source_type", "file_format"), _LENGTH_SOURCE_CASES)
def test_length_classification_uses_every_central_file_suffix(
    element: str,
    source_type: str | None,
    file_format: SourceFileFormat,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context, root = _context()
    statement_type = (
        VariableStatement
        if element == "variable"
        else NestedKeyStatement
        if element == "nestedKey"
        else GenerateStatement
    )
    statement = _statement(statement_type, f"rows{file_format.value}", source_type or "rows")
    if statement_type is GenerateStatement and file_format is SourceFileFormat.WEIGHTED_ENTITY_CSV:
        _weighted_generate(statement)
    generic = Mock(return_value=[{}, {}])
    dbunit = Mock(return_value=[{}, {}, {}])
    weighted = Mock(return_value=[1, 2, 3, 4])
    monkeypatch.setattr(io_source_router, "load_source_rows", generic)
    monkeypatch.setattr(FileUtil, "read_dbunit_to_dict_list", dbunit)
    monkeypatch.setattr(FileUtil, "read_weight_csv", weighted)
    json_list = Mock(return_value=[1, 2])
    monkeypatch.setattr(FileUtil, "read_json_to_list", json_list)
    weighted_entity = Mock(return_value=([1, 2], [{}, {}]))
    monkeypatch.setattr(FileUtil, "read_csv_having_weight_column", weighted_entity)

    set_data_source_length(context, statement)
    cache_key = data_source_cache_key(statement)

    if file_format is SourceFileFormat.WEIGHTED_CSV:
        assert root.data_source_len[cache_key] == 4
        weighted.assert_called_once_with(Path("/descriptor/rows.wgt.csv"), "|")
        generic.assert_not_called()
        dbunit.assert_not_called()
    elif file_format is SourceFileFormat.DBUNIT_XML:
        assert root.data_source_len[cache_key] == 3
        dbunit.assert_called_once_with(Path("/descriptor/rows.dbunit.xml"), "rows")
        generic.assert_not_called()
    elif file_format is SourceFileFormat.JSON and element in {"variable", "nestedKey"}:
        if source_type == "dict":
            assert cache_key not in root.data_source_len
            json_list.assert_not_called()
        else:
            assert root.data_source_len[cache_key] == 2
            json_list.assert_called_once_with(Path("/descriptor/rows.json"))
        generic.assert_not_called()
    elif file_format is SourceFileFormat.WEIGHTED_ENTITY_CSV and element == "variable":
        assert root.data_source_len[cache_key] == 2
        weighted_entity.assert_called_once_with(Path("/descriptor/rows.wgt.ent.csv"), "weight", "|")
        generic.assert_not_called()
    else:
        assert root.data_source_len[cache_key] == 2
        csv_like = file_format in (SourceFileFormat.CSV, SourceFileFormat.WEIGHTED_ENTITY_CSV)
        separator = "," if element in {"generate", "iterate"} and not csv_like else "|"
        generic.assert_called_once_with(Path(f"/descriptor/rows{file_format.value}"), separator, file_format)
        dbunit.assert_not_called()


def test_nonfile_source_still_uses_memstore_classification(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    context, root = _context()
    statement = _statement(VariableStatement, "upstream_rows", "rows")
    statement._source_entity = None
    memstore = Mock()
    memstore.get_data_len_by_type.return_value = 5
    lookup = Mock(return_value=memstore)
    root.sources = open_sources("length-test", lookup, {})
    generic = Mock(return_value=[])
    monkeypatch.setattr(io_source_router, "load_source_rows", generic)

    set_data_source_length(context, statement)

    assert root.data_source_len[("consumer", "upstream_rows", None)] == 5
    lookup.assert_called_once_with("upstream_rows")
    memstore.get_data_len_by_type.assert_called_once_with("rows")
    generic.assert_not_called()


def test_supported_file_length_never_inspects_memstore_or_client(monkeypatch: pytest.MonkeyPatch) -> None:
    context, root = _context()
    statement = _statement(VariableStatement, "rows.csv", "rows")
    reader = Mock(return_value=[{}, {}])
    root.sources = open_sources(
        "length-test", Mock(side_effect=AssertionError("file sources must bypass memstore")), {}
    )
    monkeypatch.setattr(
        root.sources, "find_client", Mock(side_effect=AssertionError("file sources must bypass clients"))
    )
    monkeypatch.setattr(io_source_router, "load_source_rows", reader)

    set_data_source_length(context, statement)

    assert root.data_source_len == {("consumer", "rows.csv", None): 2}
    reader.assert_called_once_with(Path("/descriptor/rows.csv"), "|", SourceFileFormat.CSV)


def _context_of(kind: type) -> tuple[Mock, Mock]:
    context, root = _context()
    typed = Mock(spec=kind)
    typed.root = root
    if kind is SetupContext:
        typed.within_generate = False
    return typed, root


def test_outermost_source_length_is_read_again_when_the_statement_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    context, root = _context_of(SetupContext)
    statement = _statement(VariableStatement, "rows.csv", "rows")
    root.data_source_len[("consumer", "rows.csv", None)] = 7
    reader = Mock(return_value=[{}, {}])

    monkeypatch.setattr(io_source_router, "load_source_rows", reader)
    set_data_source_length(context, statement)

    assert root.data_source_len == {("consumer", "rows.csv", None): 2}
    reader.assert_called_once()


def test_inner_source_length_keeps_the_first_row_count_and_skips_the_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    context, root = _context_of(GenIterContext)
    statement = _statement(VariableStatement, "rows.csv", "rows")
    root.data_source_len[("consumer", "rows.csv", None)] = 7
    reader = Mock()

    monkeypatch.setattr(io_source_router, "load_source_rows", reader)
    set_data_source_length(context, statement)

    assert root.data_source_len == {("consumer", "rows.csv", None): 7}
    reader.assert_not_called()


@pytest.mark.parametrize(("offset", "expected"), [(2, 3), (9, 0)])
def test_generate_offset_is_applied_before_source_length_cache(
    monkeypatch: pytest.MonkeyPatch, offset: int, expected: int
) -> None:
    context, root = _context()
    statement = _statement(GenerateStatement, "rows.csv", "rows")
    statement._source_declaration = replace(statement.source_declaration, offset=offset)
    reader = Mock(return_value=[{}, {}, {}, {}, {}])
    monkeypatch.setattr(io_source_router, "load_source_rows", reader)

    set_data_source_length(context, statement)

    assert root.data_source_len[data_source_cache_key(statement)] == expected
    reader.assert_called_once()


def test_scripted_source_length_skips_evaluation_errors() -> None:
    context, root = _context()
    context.evaluate_python_expression.side_effect = ValueError("not ready")
    statement = _statement(NestedKeyStatement, "{missing_source}", "list")

    set_data_source_length(context, statement)

    assert root.data_source_len == {}


def test_scripted_source_length_does_not_swallow_interrupts() -> None:
    context, _ = _context()
    context.evaluate_python_expression.side_effect = KeyboardInterrupt
    statement = _statement(NestedKeyStatement, "{missing_source}", "list")

    with pytest.raises(KeyboardInterrupt):
        set_data_source_length(context, statement)


@pytest.mark.parametrize(
    ("xml", "rows"),
    [
        ("<list><item><id>1</id></item><item><id>2</id></item></list>", [{"id": "1"}, {"id": "2"}]),
        ("<list><item><id>1</id></item></list>", [{"id": "1"}]),
        ("<other><a>1</a></other>", [{"other": {"a": "1"}}]),
        ("<list>hello</list>", [{"list": "hello"}]),
    ],
    ids=["many_items", "single_item", "other_document", "text_only_list"],
)
def test_xml_source_rows_are_normalised_once(tmp_path: Path, xml: str, rows: list[dict]) -> None:
    path = tmp_path / "source.xml"
    path.write_text(xml, encoding="utf-8")

    assert load_source_rows(path, ",", SourceFileFormat.XML) == rows


def test_text_only_xml_item_is_rejected_instead_of_dropped(tmp_path: Path) -> None:
    path = tmp_path / "source.xml"
    path.write_text("<list><item>Hello</item></list>", encoding="utf-8")

    with pytest.raises(ValueError, match="text-only <item>"):
        load_source_rows(path, ",", SourceFileFormat.XML)


def test_malformed_xml_source_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "source.xml"
    path.write_text("<list><item>", encoding="utf-8")

    with pytest.raises(InvalidSourceError) as caught:
        load_source_rows(path, ",", SourceFileFormat.XML)
    assert caught.value.issue_code is IssueCode.SOURCE_INVALID_XML
    assert isinstance(caught.value.__cause__, ExpatError)
