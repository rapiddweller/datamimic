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
    ATTR_SELECTOR,
    ATTR_SOURCE,
    ATTR_SOURCE_SCRIPTED,
    ATTR_WHERE,
)
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import DATA_TYPE_DICT, DATA_TYPE_LIST
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_GENERATE, EL_NESTED_KEY, EL_VARIABLE
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.product_identity import resolve_source_entity
from datamimic_ce.engine.dsl.vocabulary.references import ReferenceDeclaration
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    is_weighted_draw,
    source_capability_for,
    source_file_format,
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
    rdbms_count_source_query,
)
from datamimic_ce.engine.io.contracts import DataSourcePagination, MemstoreSource
from datamimic_ce.engine.io.data_sources.boundary.entities import resolve_source_collection
from datamimic_ce.engine.io.data_sources.boundary.models import (
    CountRead,
    GenerateSourceRequest,
    GenerateSourceRows,
    NamedQuery,
    NamedTable,
    NestedSourceRequest,
    RowPredicate,
    RowRead,
)
from datamimic_ce.engine.io.data_sources.selection import get_unique_data, select_pool, select_rows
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
    client = scope.find_client(name)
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
    is_memstore: bool = False,
    source_scripted: bool = False,
) -> None:
    # Memstore rows carry native Python values (not scripted text), so where= applies directly;
    # columns= remains file-only.
    if is_memstore:
        if columns is not None:
            raise invalid_source_error(
                code=IssueCode.GENERATE_ROW_SELECTION_FILE_ONLY,
                stmt_name=name,
                attribute=ATTR_COLUMNS,
                source_kind=source_kind,
                source_str=source,
                location=DescriptorLocation(EL_GENERATE, attribute=ATTR_SOURCE),
            )
        return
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


# File, client and memstore are mutually exclusive. Keeping their payloads typed
# lets each operation use the selected binding without inspecting the registry again.
def resolve_source(
    scope: SourceScope | None,
    element: str,
    source: str,
    source_type: str | None = None,
    *,
    has_selector: bool = False,
) -> tuple[SourceFileFormat | None, RegisteredClient | None, MemstoreSource | None]:
    capability = source_capability_for(element, source_type)
    if capability is None:
        return None, None, None
    file_format = capability.file_format(source)
    if scope is None:
        return file_format, None, None
    if element == EL_VARIABLE and has_selector and not is_weighted_draw(file_format):
        return None, scope.find_client(source), None
    if file_format is not None:
        return file_format, None, None
    if not capability.allows_client:
        return None, None, scope.memstores(source) if capability.allows_memstore else None
    if not capability.allows_memstore:
        return None, scope.find_client(source), None
    if element == EL_VARIABLE:
        client = scope.find_client(source)
        return None, client, None if client is not None else scope.memstores(source)
    memstore = scope.memstores(source)
    return None, None if memstore is not None else scope.find_client(source), memstore


def _resolve_generate_source(
    request: GenerateSourceRequest, scope: SourceScope | None
) -> tuple[SourceFileFormat | None, RegisteredClient | None, MemstoreSource | None]:
    """Resolve the binding once and refuse what no read or count of it can honor, before any source access."""
    declaration = request.declaration
    diagnostic_name = request.diagnostic_name or request.name
    file_format, client, memstore = resolve_source(scope, EL_GENERATE, request.source, declaration.source_type)
    if declaration.blank_selector_attribute and is_database_client(client):
        raise invalid_source_error(
            code=IssueCode.SOURCE_SELECTOR_BLANK,
            attribute=ATTR_SELECTOR,
            location=DescriptorLocation(EL_GENERATE, attribute=ATTR_SELECTOR),
        )
    _check_row_selection(
        diagnostic_name,
        request.source,
        request.where,
        declaration.columns,
        source_kind="memstore" if memstore is not None else "database client" if client is not None else None,
        is_memstore=memstore is not None,
        source_scripted=request.source_scripted,
    )
    if declaration.offset:
        if memstore is not None:
            raise invalid_source_error(
                code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_MEMSTORE,
                stmt_name=diagnostic_name,
                source_str=request.source,
            )
        if client is not None:
            raise invalid_source_error(
                code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_DATABASE_CLIENT,
                stmt_name=diagnostic_name,
                source_str=request.source,
            )
    return file_format, client, memstore


def count_source(request: CountRead, scope: SourceScope | None = None) -> int | None:
    """Count the source the reader will use, or return None for an unmeasured source."""
    if isinstance(request, NamedTable):
        if scope is None:
            raise ValueError("A named table requires a source scope")
        return database_count_table_length(_named_database(scope, request.source), request.table)
    if isinstance(request, GenerateSourceRequest):
        return _count_generate_source(request, scope)

    has_selector = request.selector is not None
    file_format, client, memstore = resolve_source(
        scope, request.element, request.source, request.source_type, has_selector=has_selector
    )
    if request.blank_selector_attribute is not None and is_database_client(client):
        blank = request.blank_selector_attribute
        raise invalid_source_error(
            code=IssueCode.SOURCE_SELECTOR_BLANK,
            attribute=blank,
            location=DescriptorLocation(request.element, attribute=blank),
        )

    entity = resolve_source_entity(request.source_entity, request.source_type, request.name)
    if file_format is not None:
        path = request.descriptor_dir / request.source
        separator = request.separator or request.default_separator
        if file_format is SourceFileFormat.JSON:
            if request.element == EL_NESTED_KEY and request.source_type == DATA_TYPE_DICT:
                return None
            return len(FileUtil.read_json_to_list(path))
        if file_format is SourceFileFormat.WEIGHTED_CSV:
            return len(FileUtil.read_weight_csv(path, separator))
        if file_format is SourceFileFormat.WEIGHTED_ENTITY_CSV:
            _, candidates = FileUtil.read_csv_having_weight_column(path, request.weight_column or "weight", separator)
            return len(candidates)
        return len(load_source_rows(path, separator, file_format))
    if memstore is not None:
        return memstore.get_data_len_by_type(entity)
    if client is None:
        if scope is not None:
            logger.warning(f"Data source '{request.source}' is not supported for length calculation")
        return None

    mongodb = is_mongodb_client(client)
    rdbms = is_rdbms_client(client)
    if not is_database_client(client):
        raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=type(client).__name__)

    selector = request.selector
    if selector is not None:
        query = selector() if callable(selector) else selector
        if query is None:
            return None
        if rdbms:
            label = "iterationSelector" if request.iteration_only else ATTR_SELECTOR
            return rdbms_count_source_query(client, query, request.source, label)
        try:
            return database_count_query_length(client, query)
        except ValueError:
            if not mongodb:
                raise
            if request.iteration_only:
                logger.error(f"Cannot get length of database source '{request.source}' with iterationSelector")
            return None

    return _count_table(client, entity, request.element, request.source_entity, request.source_type)


def _count_generate_source(request: GenerateSourceRequest, scope: SourceScope | None) -> int | None:
    declaration = request.declaration
    file_format, client, memstore = _resolve_generate_source(request, scope)
    if request.require_selector_count and client is None:
        return None

    entity = resolve_source_entity(declaration.source_entity, declaration.source_type, request.name)
    if file_format is not None:
        rows = _load_generate_file_pool(request.descriptor_dir / request.source, file_format, request.separator, entity)
        kept = keep_rows(rows, request.where, declaration.columns, request.diagnostic_name or request.name)
        return max(0, len(kept) - declaration.offset)
    if memstore is not None:
        if request.where is not None:
            kept = keep_rows(
                memstore.get_data_by_type(entity), request.where, None, request.diagnostic_name or request.name
            )
            return len(kept)
        return memstore.get_data_len_by_type(entity)
    if client is None:
        if scope is not None:
            logger.warning(f"Data source '{request.source}' is not supported for length calculation")
        return None

    mongodb = is_mongodb_client(client)
    rdbms = is_rdbms_client(client)
    if not (mongodb or rdbms):
        raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=type(client).__name__)

    if request.selector is not None:
        query = request.selector()
        if query is None:
            return None
        if rdbms and not request.require_selector_count:
            return rdbms_count_source_query(client, query, request.source, "selector")
        try:
            return database_count_query_length(client, query)
        except ValueError:
            if not mongodb or request.require_selector_count:
                raise
            return None

    if mongodb:
        entity = _require_generate_collection(
            resolve_source_collection(declaration.source_entity, declaration.source_type),
            expected_attributes="'type', 'selector' or 'iterationSelector'",
        )
    return _count_table(client, entity, EL_GENERATE, declaration.source_entity, declaration.source_type)


def _count_table(
    client: RegisteredClient, entity: str, element: str, source_entity: str | None, source_type: str | None
) -> int | None:
    try:
        return database_count_table_length(client, entity)
    except OperationError as error:
        attribute = "name"
        if source_entity:
            attribute = "sourceEntity"
        elif source_type:
            attribute = "type"
        error.locate_if_missing(DescriptorLocation(element, attribute=attribute))
        raise
    except ValueError:
        if not is_mongodb_client(client):
            raise
        return None


def _load_generate_file_pool(path: Path, file_format: SourceFileFormat, separator: str, entity: str) -> list[dict]:
    if source_file_format(path.name) is SourceFileFormat.WEIGHTED_CSV and not weighted_csv_has_header(path, separator):
        raise invalid_source_error(
            code=IssueCode.SOURCE_INVALID_CSV,
            name=path.name,
            location=DescriptorLocation(EL_GENERATE, attribute="source"),
            guidance=(
                "A headerless weighted .wgt.csv source is supported by <key source=...> and <variable source=...>. "
                "Add a header row to read it as plain unweighted CSV at <generate>."
            ),
        )
    if file_format is SourceFileFormat.DBUNIT_XML:
        return FileUtil.read_dbunit_to_dict_list(path, entity)
    csv_like = file_format in (SourceFileFormat.CSV, SourceFileFormat.WEIGHTED_ENTITY_CSV)
    return load_source_rows(path, separator if csv_like else ",", file_format)


def read_rows(sources: SourceScope, request: RowRead) -> GenerateSourceRows:
    """Read one generate source or an explicitly named database query."""
    if isinstance(request, NamedQuery):
        database = _named_database(sources, request.source)
        record_source_access("mongodb" if is_mongodb_client(database) else "database")
        return GenerateSourceRows(database_get_by_page_with_query(database, request.query))

    source = request.source
    declaration = request.declaration
    entity = resolve_source_entity(declaration.source_entity, declaration.source_type, request.name)
    file_format, client, memstore = _resolve_generate_source(request, sources)
    if file_format is not None:
        record_source_access(f"file_{file_format.name.lower()}")
        pool = _load_generate_file_pool(request.descriptor_dir / source, file_format, request.separator, entity)
        rows = keep_rows(pool, request.where, declaration.columns, request.diagnostic_name or request.name)
        selected = select_rows(rows, request.page, bool(request.cyclic), declaration.offset)
        return GenerateSourceRows(selected, file_format)

    if memstore is not None:
        return GenerateSourceRows(
            _read_generate_memstore_source(
                memstore,
                entity,
                request.page,
                request.cyclic,
                request.where,
                request.diagnostic_name or request.name,
            )
        )
    if client is None:
        raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=source)
    selector = request.selector() if request.selector is not None else None
    return GenerateSourceRows(
        _read_generate_database_source(
            client,
            selector,
            entity,
            resolve_source_collection(declaration.source_entity, declaration.source_type),
            request.page,
            describe_targets(sources, request.targets).has_mongodb_upsert,
        )
    )


def _require_generate_collection(
    collection: str | None, *, expected_attributes: str = "'sourceEntity', 'type' or 'selector'"
) -> str:
    if collection is None:
        raise ValueError(f"MongoDB source requires at least attribute {expected_attributes}")
    return collection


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
        else:
            rows = database_get_by_page_with_type(client, _require_generate_collection(collection), pagination)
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
    where: RowPredicate | None = None,
    stmt_name: str = "",
) -> list[dict[str, object]]:
    """Read and select one <generate> pool from raw memstore rows."""
    record_source_access("memstore")
    rows = memstore.get_data_by_type(entity)
    if where is not None:
        rows = keep_rows(rows, where, None, stmt_name)
    return select_rows(rows, pagination, bool(cyclic))


NestedSourceValue = list[dict[str, str]] | list[dict[str, object]] | list[JsonValue] | dict[str, JsonValue]


def read_nested(scope: SourceScope, request: NestedSourceRequest) -> NestedSourceValue:
    """Read a resolved nested-key source without carrying DSL statements or context."""
    source = request.source
    name = request.name
    path = request.descriptor_dir / source
    source_type = request.source_type
    source_format, _, memstore = resolve_source(scope, EL_NESTED_KEY, source, source_type)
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


def read_reference(
    scope: SourceScope,
    declaration: ReferenceDeclaration,
    page: DataSourcePagination | None,
    *,
    seed: int | Callable[[], int],
    rng: RandomSource | Callable[[], RandomSource] | None,
) -> list[dict[str, object]]:
    """Read paired columns in declaration order. Resolve randomness only after a successful read."""
    name = declaration.name
    client = scope.find_client(declaration.source)
    if not (is_rdbms_client(client) or is_mongodb_client(client)):
        raise task_config_error(code=IssueCode.TASK_REFERENCE_UNSUPPORTED_SOURCE, name=name)
    record_source_access("mongodb" if is_mongodb_client(client) else "database")
    keys = [field.source_key for field in declaration.fields]
    targets = [field.target for field in declaration.fields]
    rows = database_get_random_rows_by_columns(client, declaration.source_type, keys)
    if not rows:
        raise task_config_error(code=IssueCode.TASK_REFERENCE_NO_DATA, name=name)
    records = [dict(zip(targets, row, strict=True)) for row in rows]
    seed = seed() if callable(seed) else seed
    return _select_reference_rows(
        records,
        page,
        declaration.cyclic,
        declaration.selection,
        declaration.unique,
        seed,
        f"<reference> '{name}'",
        rng,
    )


def _select_reference_rows(
    records: list[T],
    pagination: DataSourcePagination | None,
    cyclic: bool | None,
    selection: SourceDistribution | None,
    unique: bool | None,
    seed: int,
    label: str,
    rng: RandomSource | Callable[[], RandomSource] | None,
) -> list[T]:
    """Apply reference uniqueness, distribution, or ordinary runtime RNG selection."""
    if unique:
        return get_unique_data(records, pagination, seed, label)
    if selection is SourceDistribution.ORDERED:
        return _ordered_reference_rows(records, pagination, cyclic, label)
    if selection is not None:
        return select_pool(
            records, pagination, distribution=selection, cyclic=cyclic, seed=seed, unique=False, label=label
        )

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
