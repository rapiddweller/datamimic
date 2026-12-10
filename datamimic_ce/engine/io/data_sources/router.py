"""Route scalar source requests to IO-owned readers and row selectors."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable
from contextvars import ContextVar, Token
from pathlib import Path
from types import TracebackType
from typing import TypeVar

from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    ATTR_COLUMNS,
    ATTR_SOURCE,
    ATTR_SOURCE_SCRIPTED,
    ATTR_WHERE,
)
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import DATA_TYPE_DICT, DATA_TYPE_LIST
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_GENERATE, EL_NESTED_KEY
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format,
    source_file_format_for,
)
from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.operations import (
    database_count_query_length,
    database_count_table_length,
    database_get_by_page_with_query,
    database_get_by_page_with_type,
    database_get_random_rows_by_columns,
    is_database_client,
    is_mongodb_client,
    is_rdbms_client,
    mongodb_count_collection,
    rdbms_count_source_query,
)
from datamimic_ce.engine.io.contracts import DataSourcePagination, MemstoreSource
from datamimic_ce.engine.io.data_sources.boundary.entities import resolve_source_collection, resolve_source_entity
from datamimic_ce.engine.io.data_sources.boundary.models import (
    CountRead,
    GenerateSourceRequest,
    GenerateSourceRows,
    NamedQuery,
    NamedTable,
    NestedSourceRequest,
    ReferenceSourceRequest,
    RowPredicate,
    RowRead,
)
from datamimic_ce.engine.io.data_sources.selection import get_distributed_data, get_unique_data, select_rows
from datamimic_ce.engine.io.exporters.core.routing import describe_targets
from datamimic_ce.engine.io.files.readers import FileUtil, JsonValue, load_source_rows, weighted_csv_has_header
from datamimic_ce.engine.io.source_scope import SourceScope
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    OperationError,
    invalid_source_error,
    task_config_error,
)
from datamimic_ce.randomness import RandomSource

logger = logging.getLogger("DATAMIMIC")
T = TypeVar("T")


_source_accesses: ContextVar[Counter[str] | None] = ContextVar("source_accesses", default=None)


class SourceAccessCapture:
    """Collect routed read requests for one execution, without resource locators."""

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()
        self._token: Token[Counter[str] | None] | None = None

    def __enter__(self) -> SourceAccessCapture:
        if self._token is not None:
            raise RuntimeError("Source access capture is already active")
        self._counts.clear()
        self._token = _source_accesses.set(self._counts)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc_value: BaseException | None, traceback: TracebackType | None
    ) -> None:
        if self._token is not None:
            _source_accesses.reset(self._token)
            self._token = None

    def snapshot(self) -> tuple[tuple[str, int], ...]:
        return tuple(sorted(self._counts.items()))


def record_source_access(source_type: str) -> None:
    counts = _source_accesses.get()
    if counts is not None:
        counts[source_type] += 1


def keep_rows(
    rows: list[dict], where: RowPredicate | None, columns: tuple[str, ...] | None, stmt_name: str
) -> list[dict]:
    """Refuse a columns= name that no source row has, then keep the rows that where= accepts, in file order."""
    if columns and rows:
        present = {key for row in rows for key in row}
        for column in columns:
            if column not in present:
                raise invalid_source_error(
                    code=IssueCode.SOURCE_COLUMN_UNKNOWN,
                    stmt_name=stmt_name,
                    column=column,
                    location=DescriptorLocation(EL_GENERATE, attribute="columns"),
                )
    return rows if where is None else list(filter(where, rows))


def _named_database(scope: SourceScope, name: str) -> RegisteredClient:
    client = scope._clients.get(name)
    if client is None:
        raise ValueError(f"Client with id '{name}' not found")
    if not is_database_client(client):
        raise ValueError(f"Client with id '{name}' is not a DatabaseClient, but a {type(client)}")
    return client


def _check_row_selection(
    name: str,
    source: str,
    where: RowPredicate | None,
    columns: tuple[str, ...] | None,
    *,
    source_kind: str | None = None,
    source_scripted: bool = False,
) -> None:
    attribute = ATTR_WHERE if where is not None else ATTR_COLUMNS if columns is not None else None
    if attribute is None:
        return
    if source_kind is not None:
        raise invalid_source_error(
            code=IssueCode.GENERATE_ROW_SELECTION_FILE_ONLY,
            stmt_name=name,
            attribute=attribute,
            source_kind=source_kind,
            source_str=source,
            location=DescriptorLocation(EL_GENERATE, attribute=ATTR_SOURCE),
        )
    if source_scripted:
        raise invalid_source_error(
            code=IssueCode.GENERATE_ROW_SELECTION_SOURCE_SCRIPTED,
            stmt_name=name,
            location=DescriptorLocation(EL_GENERATE, attribute=ATTR_SOURCE_SCRIPTED),
        )


def count_source(request: CountRead, scope: SourceScope | None = None) -> int | None:
    """Count a file or a source bound to this execution scope."""
    if isinstance(request, NamedTable):
        if scope is None:
            raise ValueError("A named table requires a source scope")
        return database_count_table_length(_named_database(scope, request.source), request.table)
    source_format = source_file_format_for(request.element, request.source, request.source_type)
    memstore = scope.memstores(request.source) if scope is not None and source_format is None else None
    client = (
        scope._clients.get(request.source) if scope is not None and source_format is None and memstore is None else None
    )
    if request.blank_selector_attribute is not None and is_database_client(client):
        blank = request.blank_selector_attribute
        raise invalid_source_error(
            code=IssueCode.SOURCE_SELECTOR_BLANK,
            attribute=blank,
            location=DescriptorLocation(request.element, attribute=blank),
        )
    if request.element == EL_GENERATE:
        _check_row_selection(
            request.source_id[0] or request.name,
            request.source,
            request.where,
            request.columns,
            source_kind="memstore" if memstore is not None else "database client" if client is not None else None,
            source_scripted=request.source_scripted,
        )
    if request.require_selector_count and client is None:
        return None
    if source_format is SourceFileFormat.DBUNIT_XML:
        entity = resolve_source_entity(request.source_entity, request.source_type, request.name)
        table = FileUtil.read_dbunit_to_dict_list(request.descriptor_dir / request.source, entity)
        return len(keep_rows(table, request.where, request.columns, request.name))
    if source_format is SourceFileFormat.WEIGHTED_CSV:
        return len(
            FileUtil.read_weight_csv(
                request.descriptor_dir / request.source, request.separator or request.default_separator
            )
        )
    if source_format is not None:
        rows = load_source_rows(
            request.descriptor_dir / request.source,
            request.separator or request.default_separator,
            source_format,
        )
        return len(keep_rows(rows, request.where, request.columns, request.name))
    if scope is None:
        return None
    if memstore is not None:
        return memstore.get_data_len_by_type(
            resolve_source_entity(request.source_entity, request.source_type, request.name)
        )
    if client is None:
        logger.warning(f"Data source '{request.source}' is not supported for length calculation")
        return None

    selector = request.selector() if callable(request.selector) else request.selector
    iteration_selector = (
        request.iteration_selector() if callable(request.iteration_selector) else request.iteration_selector
    )
    if request.iteration_selector is not None and iteration_selector is None and selector is None:
        return None
    if request.require_selector_count and selector is not None and is_database_client(client):
        return database_count_query_length(client, selector)
    if is_rdbms_client(client):
        if selector is not None:
            return rdbms_count_source_query(client, selector, request.source, "selector")
        if iteration_selector is not None:
            return rdbms_count_source_query(client, iteration_selector, request.source, "iterationSelector")
        if request.source_entity is not None or request.source_type is not None:
            entity = resolve_source_entity(request.source_entity, request.source_type, request.name)
            try:
                return database_count_table_length(client, entity)
            except OperationError as error:
                if error.location is None:
                    error.location = DescriptorLocation(
                        request.element, attribute="sourceEntity" if request.source_entity is not None else "type"
                    )
                raise
        return 0

    if is_mongodb_client(client):
        if selector is not None:
            try:
                return database_count_query_length(client, selector)
            except ValueError:
                return None
        collection = resolve_source_collection(request.source_entity, request.source_type)
        if collection is not None:
            try:
                return mongodb_count_collection(client, collection)
            except ValueError:
                return None
        if iteration_selector is not None:
            try:
                return database_count_query_length(client, iteration_selector)
            except ValueError:
                logger.error(f"Cannot get length of database source '{request.source}' with iterationSelector")
                return None
        raise ValueError("MongoDB source requires at least attribute 'type', 'selector' or 'iterationSelector'")

    raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=type(client).__name__)


def _read_generate_file_source(request: GenerateSourceRequest) -> GenerateSourceRows | None:
    """Classify and read a <generate> file source, or return None for a non-file source."""
    file_path = request.descriptor_dir / request.source
    file_format = source_file_format_for(EL_GENERATE, request.source)
    if source_file_format(request.source) is SourceFileFormat.WEIGHTED_CSV and not weighted_csv_has_header(
        file_path, request.separator
    ):
        raise invalid_source_error(
            code=IssueCode.SOURCE_INVALID_CSV,
            name=Path(request.source).name,
            location=DescriptorLocation(EL_GENERATE, attribute="source"),
            guidance=(
                "A headerless weighted .wgt.csv source is supported by <key source=...> and <variable source=...>. "
                "Add a header row to read it as plain unweighted CSV at <generate>."
            ),
        )
    if file_format is None:
        return None

    record_source_access(f"file_{file_format.name.lower()}")
    rows: list[dict]
    if file_format is SourceFileFormat.DBUNIT_XML:
        rows = FileUtil.read_dbunit_to_dict_list(
            file_path, resolve_source_entity(request.source_entity, request.source_type, request.name)
        )
        rows = keep_rows(rows, request.where, request.columns, request.diagnostic_name or request.name)[
            request.offset :
        ]
    else:
        loaded: list[dict] = load_source_rows(
            file_path, request.separator if file_format is SourceFileFormat.CSV else ",", file_format
        )
        rows = select_rows(
            keep_rows(loaded, request.where, request.columns, request.diagnostic_name or request.name),
            request.page,
            False if request.cyclic is None else request.cyclic,
            request.offset,
        )
    return GenerateSourceRows(rows, file_format)


def read_rows(sources: SourceScope, request: RowRead) -> GenerateSourceRows:
    """Read one generate source or an explicitly named database query."""
    if isinstance(request, NamedQuery):
        database = _named_database(sources, request.source)
        record_source_access("mongodb" if is_mongodb_client(database) else "database")
        return GenerateSourceRows(database_get_by_page_with_query(database, request.query))

    file_rows = _read_generate_file_source(request)
    if file_rows is not None:
        return file_rows
    source = request.source
    diagnostic_name = request.diagnostic_name or request.name
    entity = resolve_source_entity(request.source_entity, request.source_type, request.name)
    memstore = sources.memstores(source)
    if memstore is not None:
        _check_row_selection(diagnostic_name, source, request.where, request.columns, source_kind="memstore")
        if request.offset:
            raise invalid_source_error(
                code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_MEMSTORE, stmt_name=diagnostic_name, source_str=source
            )
        return GenerateSourceRows(_read_generate_memstore_source(memstore, entity, request.page, request.cyclic))
    client = sources._clients.get(source)
    if client is None:
        raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=source)
    _check_row_selection(diagnostic_name, source, request.where, request.columns, source_kind="database client")
    if request.offset:
        raise invalid_source_error(
            code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_DATABASE_CLIENT, stmt_name=diagnostic_name, source_str=source
        )
    selector = request.selector() if request.selector is not None else None
    return GenerateSourceRows(
        _read_generate_database_source(
            client,
            selector,
            entity,
            request.source_entity or request.source_type,
            request.page,
            describe_targets(sources, request.targets).has_mongodb_upsert,
        )
    )


def _read_generate_database_source(
    client: RegisteredClient,
    selector: str | None,
    entity: str,
    collection: str | None,
    pagination: DataSourcePagination | None,
    has_upsert_target: bool,
) -> list[dict[str, object]]:
    """Read one resolved database source for a <generate> statement."""
    if is_mongodb_client(client):
        record_source_access("mongodb")
        if selector is not None:
            rows = database_get_by_page_with_query(client, selector, pagination)
        elif collection is not None:
            rows = database_get_by_page_with_type(client, collection, pagination)
        else:
            raise ValueError(
                "MongoDB source requires at least attribute 'sourceEntity', 'type', 'selector' or 'iterationSelector'"
            )
        if not rows and has_upsert_target:
            return [{}]
        return rows
    if is_rdbms_client(client):
        record_source_access("database")
        if selector is not None:
            return database_get_by_page_with_query(client, selector, pagination)
        return database_get_by_page_with_type(client, entity, pagination)
    raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=type(client).__name__)


def _read_generate_memstore_source(
    memstore: MemstoreSource,
    entity: str | None,
    pagination: DataSourcePagination | None,
    cyclic: bool | None,
) -> list[dict[str, object]]:
    """Read and select one <generate> pool from raw memstore rows."""
    record_source_access("memstore")
    return select_rows(memstore.get_data_by_type(entity), pagination, bool(cyclic))


NestedSourceValue = list[dict[str, str]] | list[dict[str, object]] | list[JsonValue] | dict[str, JsonValue]


def read_nested(scope: SourceScope, request: NestedSourceRequest) -> NestedSourceValue:
    """Read a resolved nested-key source without carrying DSL statements or context."""
    source = request.source
    name = request.name
    path = request.descriptor_dir / source
    source_type = request.source_type
    source_format = source_file_format_for(EL_NESTED_KEY, source, source_type)
    memstore = scope.memstores(source) if source_format is None and source_type != DATA_TYPE_DICT else None
    if source_format is not None:
        record_source_access(f"file_{source_format.name.lower()}")
    elif memstore is not None:
        record_source_access("memstore")
    if source_type == DATA_TYPE_LIST:
        if source_format is SourceFileFormat.CSV:
            return FileUtil.read_csv_to_dict_list(path, request.separator or request.default_separator)
        if source_format is SourceFileFormat.JSON:
            return FileUtil.read_json_to_list(path)
        if memstore is not None:
            return select_rows(
                memstore.get_data_by_type(resolve_source_entity(request.source_entity, source_type, name)),
                None,
                bool(request.cyclic),
            )
        raise invalid_source_error(code=IssueCode.TASK_NESTEDKEY_INVALID_SOURCE, source=source, name=name)

    if source_type == DATA_TYPE_DICT:
        if source_format is SourceFileFormat.JSON:
            return FileUtil.read_json_to_dict(path)
        raise invalid_source_error(code=IssueCode.TASK_NESTEDKEY_DICT_SOURCE_UNSUPPORTED, source=source, name=name)

    if memstore is not None:
        return select_rows(
            memstore.get_data_by_type(resolve_source_entity(request.source_entity, source_type, name)),
            None,
            bool(request.cyclic),
        )
    raise invalid_source_error(code=IssueCode.TASK_NESTEDKEY_SOURCE_UNSUPPORTED, source=request.expression, name=name)


def read_reference(scope: SourceScope, request: ReferenceSourceRequest) -> list[dict[str, object]]:
    """Read, map and select one named reference pool."""
    name = request.name
    client = scope._clients.get(request.source)
    if not (is_rdbms_client(client) or is_mongodb_client(client)):
        raise task_config_error(code=IssueCode.TASK_REFERENCE_UNSUPPORTED_SOURCE, name=name)
    record_source_access("mongodb" if is_mongodb_client(client) else "database")
    rows = database_get_random_rows_by_columns(client, request.source_type, request.keys)
    if not rows:
        raise task_config_error(code=IssueCode.TASK_REFERENCE_NO_DATA, name=name)
    records = [dict(zip(request.target_fields, row, strict=True)) for row in rows]
    seed = request.seed() if callable(request.seed) else request.seed
    return _select_reference_rows(
        records,
        request.page,
        request.cyclic,
        SourceDistribution.coerce(request.distribution),
        request.distribution is not None,
        request.unique,
        seed,
        f"<reference> '{name}'",
        request.rng,
        request.distribution is None and request.cyclic,
    )


def _select_reference_rows(
    records: list[T],
    pagination: DataSourcePagination | None,
    cyclic: bool | None,
    distribution: SourceDistribution,
    distribution_explicit: bool,
    unique: bool | None,
    seed: int,
    label: str,
    rng: RandomSource | Callable[[], RandomSource] | None,
    default_cyclic_ordered: bool | None,
) -> list[T]:
    """Apply reference uniqueness, distribution, or ordinary runtime RNG selection."""
    if unique:
        return get_unique_data(records, pagination, seed, label)
    if distribution is SourceDistribution.ORDERED or default_cyclic_ordered:
        return _ordered_reference_rows(records, pagination, cyclic, label)
    if (distribution_explicit and distribution is not SourceDistribution.RANDOM) or cyclic:
        return get_distributed_data(records, pagination, cyclic, seed, distribution)

    size = pagination.limit if pagination is not None else 1
    if size <= 0:
        return []
    if rng is None:
        raise TypeError("Random source is required for positive random reference selection")
    caller_rng = rng() if callable(rng) else rng
    return [caller_rng.choice(records) for _ in range(size)]


def _ordered_reference_rows(
    records: list[T],
    pagination: DataSourcePagination | None,
    cyclic: bool | None,
    label: str,
) -> list[T]:
    if pagination is None:
        return records
    start = pagination.skip
    size = pagination.limit
    if cyclic:
        return [records[(start + index) % len(records)] for index in range(size)]
    if start + size > len(records):
        raise task_config_error(code=IssueCode.TASK_REFERENCE_ORDERED_EXHAUSTED, name=label, count=len(records))
    return records[start : start + size]
