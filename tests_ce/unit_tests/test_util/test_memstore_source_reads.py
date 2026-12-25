"""Memstore is raw storage; IO owns source windows and Runtime owns orchestration."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceDeclaration
from datamimic_ce.engine.io.api import Memstore, NestedSourceRequest, open_sources, read_values
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.engine.io.data_sources import router as io_source_router
from datamimic_ce.engine.io.data_sources.boundary.models import VariableSourceRequest
from datamimic_ce.engine.runtime.tasks.sources import generate as generate_source_router

ROWS = [{"id": 1}, {"id": 2}, {"id": 3}]


class _RawMemstore:
    """Expose only raw reads, so source operations cannot delegate selection to Memstore."""

    def __init__(self, rows: list[dict[str, object]] | None = None) -> None:
        self.rows = {} if rows is None else {"rows": rows}

    def get_all_data_by_type(self, product_type: str) -> list[dict[str, object]]:
        return self.rows.get(product_type, [])

    def get_data_by_type(self, product_type: str) -> list[dict[str, object]]:
        try:
            return self.rows[product_type]
        except KeyError as error:
            raise KeyError(f"Data naming '{product_type}' is empty in memstore") from error


def _scope(memstore):
    return open_sources("memstore-test", lambda name: memstore if name == "mem" else None, {})


def test_generate_memstore_source_selects_window_and_wraps_cyclically() -> None:
    read = io_source_router._read_generate_memstore_source
    memstore = _RawMemstore(ROWS)

    assert read(memstore, "rows", DataSourcePagination(skip=1, limit=2), False) == [
        {"id": 2},
        {"id": 3},
    ]
    assert read(memstore, "rows", DataSourcePagination(skip=2, limit=4), True) == [
        {"id": 3},
        {"id": 1},
        {"id": 2},
        {"id": 3},
    ]


def test_variable_memstore_source_selects_page_and_cycle_from_raw_rows() -> None:
    request = VariableSourceRequest(
        source="mem",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="rows",
        source_type=None,
        name="rows",
        materialize_full_pool=False,
        cyclic=True,
    )

    rows = read_values(
        _scope(_RawMemstore(ROWS)),
        request,
        DataSourcePagination(skip=2, limit=4),
    )

    assert list(rows or []) == [{"id": 3}, {"id": 1}, {"id": 2}, {"id": 3}]


def test_variable_full_pool_missing_is_empty_but_paged_missing_is_strict() -> None:
    raw_memstore = _RawMemstore()
    full_pool_request = VariableSourceRequest(
        source="mem",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="missing",
        source_type=None,
        name="missing",
        materialize_full_pool=True,
        cyclic=False,
    )
    paged_request = VariableSourceRequest(
        source="mem",
        descriptor_dir=Path("/descriptor"),
        separator="|",
        source_entity="missing",
        source_type=None,
        name="missing",
        materialize_full_pool=False,
        cyclic=False,
    )

    assert read_values(_scope(raw_memstore), full_pool_request, None) == []
    with pytest.raises(KeyError, match="Data naming 'missing' is empty in memstore"):
        read_values(_scope(raw_memstore), paged_request, DataSourcePagination(skip=0, limit=1))


def test_nested_key_memstore_source_reads_raw_rows_for_io_owned_windowing() -> None:
    rows = io_source_router.read_nested(
        _scope(_RawMemstore(ROWS)),
        NestedSourceRequest("mem", "mem", Path("/descriptor"), "list", "rows", "rows", None, "|", True),
    )

    assert rows == ROWS


@pytest.mark.parametrize("source_type", ["list", None])
@pytest.mark.parametrize("cyclic", [False, True])
def test_nested_key_memstore_keeps_native_values_and_copy_policy(source_type, cyclic) -> None:
    sentinel = object()
    row = {"amount": Decimal("1.25"), "sentinel": sentinel, "nested": [1, {"value": 2}]}
    memstore = _RawMemstore([row])

    result = io_source_router.read_nested(
        _scope(memstore),
        NestedSourceRequest("mem", "mem", Path("/descriptor"), source_type, "rows", "rows", None, "|", cyclic),
    )

    assert isinstance(result, list)
    assert len(result) == 1
    assert result is not memstore.rows["rows"]
    assert result[0]["amount"] == Decimal("1.25")
    assert result[0]["nested"] == row["nested"]
    if cyclic:
        assert result[0] is not row
        assert result[0]["nested"] is not row["nested"]
        assert result[0]["sentinel"] is not sentinel
    else:
        assert result[0] is row
        assert result[0]["sentinel"] is sentinel


def test_nested_key_missing_memstore_entity_keeps_strict_error() -> None:
    with pytest.raises(KeyError, match="Data naming 'missing' is empty in memstore"):
        io_source_router.read_nested(
            _scope(_RawMemstore()),
            NestedSourceRequest("mem", "mem", Path("/descriptor"), "list", "missing", "rows", None, "|", False),
        )


def test_runtime_generate_routes_memstore_reads_through_io_facade(monkeypatch: pytest.MonkeyPatch) -> None:
    memstore = _RawMemstore(ROWS)
    source_read = Mock(return_value=[{"id": 2}])
    monkeypatch.setattr(io_source_router, "_read_generate_memstore_source", source_read)
    root = SimpleNamespace(
        descriptor_dir=Path("/descriptor"),
        default_separator="|",
        default_variable_prefix="{{",
        default_variable_suffix="}}",
        source_scripted=lambda explicit: bool(explicit),
        sources=_scope(memstore),
    )
    context = SimpleNamespace(root=root)
    statement = SimpleNamespace(
        source_tag=None,
        source_line=None,
        source="mem",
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
        cyclic=True,
        full_name="products",
        name="products",
        targets=set(),
    )
    pagination = DataSourcePagination(skip=1, limit=1)

    rows, build_from_source = generate_source_router.load_generate_source(context, statement, pagination)

    assert rows == [{"id": 2}]
    assert build_from_source is True
    source_read.assert_called_once_with(memstore, "rows", pagination, True, None, "products")


def test_memstore_row_lookup_distinguishes_missing_from_present_empty() -> None:
    memstore = Memstore("mem")
    memstore.consume(("empty", []))

    with pytest.raises(KeyError, match="Data naming 'missing' is empty in memstore"):
        memstore.get_data_by_type("missing")

    assert memstore.get_data_by_type("empty") == []
    with pytest.raises(KeyError, match="Data naming 'missing' is empty in memstore"):
        memstore.get_data_len_by_type("missing")
    assert memstore.get_data_len_by_type("empty") == 0
    with pytest.raises(KeyError, match="Data naming 'missing' is empty in memstore"):
        memstore.entityCount("missing")
    assert memstore.entityCount("empty") == 0
