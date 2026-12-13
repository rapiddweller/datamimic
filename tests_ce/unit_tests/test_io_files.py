import json
from typing import get_type_hints

import pytest

from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration, SourceFileFormat
from datamimic_ce.engine.io.api import GenerateSourceRequest, NestedSourceRequest, open_sources, read_nested, read_rows
from datamimic_ce.engine.io.files.cache import FileContentStorage
from datamimic_ce.engine.io.files.readers import FileUtil
from datamimic_ce.errors import InvalidSourceError, IssueCode


def _read_nested(directory, source, source_type, separator=None, cyclic=False):
    return read_nested(
        open_sources("file-test", lambda _: None, {}),
        NestedSourceRequest(source, source, directory, source_type, None, "items", separator, "|", cyclic),
    )


def _read_generate_file(directory, source):
    return read_rows(
        open_sources("file-test", lambda _: None, {}),
        GenerateSourceRequest(
            declaration=SourceDeclaration(None, None, None, None, None, None, 0, None, None),
            source=source,
            descriptor_dir=directory,
            name="rows",
            separator="|",
            source_scripted=False,
            where=None,
            selector=None,
            page=None,
            cyclic=False,
            targets=set(),
        ),
    )


def test_nested_source_return_preserves_producer_container_types():
    assert get_type_hints(read_nested)["return"] == (
        get_type_hints(FileUtil.read_csv_to_dict_list)["return"]
        | get_type_hints(FileUtil.read_json_to_list)["return"]
        | get_type_hints(FileUtil.read_json_to_dict)["return"]
        | list[dict[str, object]]
    )


@pytest.mark.parametrize(
    ("source_type", "value"),
    [
        ("list", [1, "scalar", None, {"nested": [True, 2.5]}]),
        ("list", []),
        ("dict", {"nested": [1, None, {"value": False}]}),
        ("dict", {}),
    ],
)
def test_nested_json_source_preserves_cached_root_identity(tmp_path, source_type, value):
    path = tmp_path / "items.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    cached = FileUtil.read_json(path)

    result = _read_nested(tmp_path, path.name, source_type, cyclic=True)

    assert result == value
    assert result is cached


@pytest.mark.parametrize("separator", [None, ";"])
def test_nested_csv_source_keeps_separator_string_cells_and_order(tmp_path, separator):
    path = tmp_path / "items.csv"
    delimiter = separator or "|"
    path.write_text(f"id{delimiter}name\n007{delimiter}Ada\n008{delimiter}Grace\n", encoding="utf-8")

    assert _read_nested(tmp_path, path.name, "list", separator) == [
        {"id": "007", "name": "Ada"},
        {"id": "008", "name": "Grace"},
    ]


@pytest.mark.parametrize(
    ("source", "source_type", "contents", "error", "message"),
    [
        ("missing.json", "list", None, FileNotFoundError, "not found"),
        ("missing.csv", "list", None, FileNotFoundError, "not found"),
        ("items.json", "list", "{", InvalidSourceError, "Invalid JSON"),
        ("items.json", "list", "{}", ValueError, "must contain a list of objects"),
        ("items.json", "dict", "[]", InvalidSourceError, "Expected a JSON dictionary"),
        ("items.csv", "dict", None, ValueError, "does not support format items.csv"),
        ("items.unknown", "list", None, ValueError, "Invalid source 'items.unknown'"),
        ("items.unknown", None, None, ValueError, "Cannot load data from source"),
    ],
)
def test_nested_source_keeps_native_errors(tmp_path, source, source_type, contents, error, message):
    if contents is not None:
        (tmp_path / source).write_text(contents, encoding="utf-8")

    with pytest.raises(error, match=message) as caught:
        _read_nested(tmp_path, source, source_type)
    if contents == "{":
        assert caught.value.issue_code is IssueCode.SOURCE_INVALID_JSON
        assert type(caught.value.__cause__) is json.JSONDecodeError
        assert "Expecting property name" in caught.value.__cause__.msg
    if source_type == "dict" and contents == "[]":
        assert caught.value.issue_code is IssueCode.SOURCE_JSON_ROOT_INVALID


@pytest.mark.parametrize(
    ("value",),
    [
        (None,),
        (False,),
        (7,),
        (3.5,),
        ("scalar root",),
        ([1, {"nested": [True, None, "text"]}],),
    ],
)
def test_read_json_preserves_scalar_and_recursive_roots(tmp_path, value):
    path = tmp_path / "value.json"
    path.write_text(json.dumps(value), encoding="utf-8")

    assert FileUtil.read_json(path) == value


def test_read_json_to_list_preserves_list_roots_with_scalar_values(tmp_path):
    path = tmp_path / "scalar.json"
    path.write_text('[1, "scalar item"]', encoding="utf-8")

    assert FileUtil.read_json_to_list(path) == [1, "scalar item"]


def test_read_json_to_list_rejects_non_list_roots(tmp_path):
    path = tmp_path / "scalar.json"
    path.write_text('"scalar root"', encoding="utf-8")

    with pytest.raises(ValueError, match="must contain a list of objects"):
        FileUtil.read_json_to_list(path)


def test_generate_xml_source_preserves_cached_document_identity(tmp_path):
    path = tmp_path / "cached.xml"
    sentinel = object()
    document = {42: sentinel}
    cache_key = str(path)
    assert cache_key not in FileContentStorage._file_data_cache

    try:
        assert FileContentStorage.load_file_with_custom_func(cache_key, lambda: document) is document
        assert FileContentStorage.load_file_with_custom_func(cache_key, lambda: pytest.fail("cache miss")) is document
        source = _read_generate_file(tmp_path, path.name)

        assert not path.exists()
        assert source is not None
        assert source.file_format is SourceFileFormat.XML
        assert source.rows[0] is document
        assert source.rows[0][42] is sentinel
    finally:
        FileContentStorage._file_data_cache.pop(cache_key, None)


def test_generate_xml_source_rejects_cached_non_dict_document(tmp_path):
    path = tmp_path / "cached.xml"
    cache_key = str(path)
    rows = [42]
    assert cache_key not in FileContentStorage._file_data_cache

    try:
        assert FileContentStorage.load_file_with_custom_func(cache_key, lambda: rows) is rows
        with pytest.raises(ValueError) as exc_info:
            _read_generate_file(tmp_path, path.name)

        assert not path.exists()
        assert type(exc_info.value) is InvalidSourceError
        assert exc_info.value.issue_code is IssueCode.SOURCE_XML_ROOT_INVALID
        assert path.name in str(exc_info.value)
        assert str(tmp_path) not in str(exc_info.value)
        assert FileContentStorage.load_file_with_cache(cache_key) is rows
        assert rows == [42]
    finally:
        FileContentStorage._file_data_cache.pop(cache_key, None)


def test_csv_raw_reader_caches_quoted_rows(tmp_path):
    path = tmp_path / "quoted.csv"
    path.write_text('name|note\nAda|"uses | delimiter"\n', encoding="utf-8")

    assert FileUtil._read_raw_csv(path, "|") == [("name", "note"), ("Ada", "uses | delimiter")]

    path.unlink()
    assert FileUtil._read_raw_csv(path, "|") == [("name", "note"), ("Ada", "uses | delimiter")]


def test_csv_readers_preserve_bom_and_ragged_row_behavior(tmp_path):
    path = tmp_path / "ragged.csv"
    path.write_text("\ufeffname,value\nAda\nGrace,compiler,extra\n", encoding="utf-8")

    assert FileUtil.read_csv_to_dict_of_tuples_with_header(path) == (
        {"name": 0, "value": 1},
        [("Ada",), ("Grace", "compiler", "extra")],
    )
    assert FileUtil.read_csv_to_dict_list(path, ",") == [
        {"\ufeffname": "Ada"},
        {"\ufeffname": "Grace", "value": "compiler"},
    ]


@pytest.mark.parametrize("weight_column", ["weight", "chance"])
def test_weighted_csv_reader_preserves_string_rows_and_repeated_reads(tmp_path, weight_column):
    path = tmp_path / "weighted.csv"
    path.write_text(
        f'account id,display name,{weight_column}\n007,"A, Inc.",1.5\n008,Grace,2\n',
        encoding="utf-8",
    )

    expected = (
        [1.5, 2.0],
        [
            {"account id": "007", "display name": "A, Inc."},
            {"account id": "008", "display name": "Grace"},
        ],
    )
    assert FileUtil.read_csv_having_weight_column(path, weight_column) == expected
    assert FileUtil.read_csv_having_weight_column(path, weight_column) == expected


def test_csv_reader_rejects_malformed_cached_rows(tmp_path):
    path = tmp_path / "cached.csv"
    FileContentStorage._file_data_cache[str(path)] = [("valid",), (1,)]

    with pytest.raises(ValueError, match="Cached CSV data.*invalid shape"):
        FileUtil._read_raw_csv(path, ",")


def test_csv_empty_file_is_empty_for_raw_and_dict_readers(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("", encoding="utf-8")

    assert FileUtil._read_raw_csv(path, ",") == []
    assert FileUtil.read_csv_to_dict_list(path, ",") == []
    with pytest.raises(IndexError):
        FileUtil.read_csv_to_dict_of_tuples_with_header(path)


def test_csv_reader_annotations_are_narrow():
    assert get_type_hints(FileUtil._read_raw_csv)["return"] == list[tuple[str, ...]]
    assert get_type_hints(FileUtil.read_csv_to_dict_list)["return"] == list[dict[str, str]]
    assert (
        get_type_hints(FileUtil.read_csv_having_weight_column).get("return") == tuple[list[float], list[dict[str, str]]]
    )
    assert (
        get_type_hints(FileUtil.read_csv_to_dict_of_tuples_with_header)["return"]
        == tuple[dict[str, int], list[tuple[str, ...]]]
    )
    assert get_type_hints(FileUtil.read_csv_to_list_of_tuples_without_header)["return"] == list[tuple[str, ...]]


def test_file_content_cache_rereads_changed_file(tmp_path):
    path = tmp_path / "changing.json"
    path.write_text('[{"a": 1}]', encoding="utf-8")
    try:
        assert FileUtil.read_json_to_list(path) == [{"a": 1}]
        assert FileUtil.read_json_to_list(path) == [{"a": 1}]
        path.write_text('[{"a": 2}, {"a": 3}]', encoding="utf-8")
        assert FileUtil.read_json_to_list(path) == [{"a": 2}, {"a": 3}]
    finally:
        FileContentStorage._file_data_cache.pop(str(path), None)
        FileContentStorage._file_signatures.pop(str(path), None)
        FileContentStorage._file_variants.pop(str(path), None)


def test_file_content_cache_reads_a_file_again_for_another_separator_or_reader(tmp_path):
    """The cache holds content for the way it was read: the same path with another separator must not return the
    first parse."""
    path = tmp_path / "data.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    key = str(path)
    try:
        assert FileUtil.read_csv_to_dict_list(path, "|") == [{"a,b": "1,2"}]
        assert FileUtil.read_csv_to_dict_list(path, ",") == [{"a": "1", "b": "2"}]
        assert FileUtil.read_csv_to_dict_list(path, ",") == [{"a": "1", "b": "2"}]
        with pytest.raises(ValueError, match="column spec"):
            FileUtil.read_fixed_width_to_dict_list(path)
    finally:
        for store in (FileContentStorage._file_data_cache, FileContentStorage._file_signatures):
            store.pop(key, None)
        FileContentStorage._file_variants.pop(key, None)
