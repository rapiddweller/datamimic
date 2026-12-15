"""IO operations for variable source reads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeAlias

from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_VARIABLE
from datamimic_ce.engine.dsl.vocabulary.product_identity import resolve_source_entity
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat, is_weighted_draw
from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.operations import (
    database_count_query_length,
    database_get_by_page_with_query,
    database_get_by_page_with_type,
    is_database_client,
    is_mongodb_client,
)
from datamimic_ce.engine.io.contracts import DataSourcePagination, MemstoreSource
from datamimic_ce.engine.io.data_sources.boundary.models import VariableSourceRequest
from datamimic_ce.engine.io.data_sources.router import record_source_access, resolve_source
from datamimic_ce.engine.io.data_sources.selection import (
    select_pool,
    select_row_iterator,
    select_rows,
)
from datamimic_ce.engine.io.data_sources.weighted_data_source import WeightedDataSource
from datamimic_ce.engine.io.data_sources.weighted_entity_data_source import WeightedEntityDataSource
from datamimic_ce.engine.io.files.readers import FileUtil
from datamimic_ce.engine.io.source_scope import SourceScope
from datamimic_ce.errors import IssueCode, invalid_source_error, task_config_error

VariableValues: TypeAlias = Iterable[object]


def read_variable_query(
    client: RegisteredClient,
    rendered_selector: str,
    pagination: DataSourcePagination | None,
    *,
    full_pool: bool,
    cached_length: int | None,
    cyclic: bool,
) -> list[dict[str, object]]:
    """Read a selector-backed variable pool or its requested page."""
    record_source_access("mongodb" if is_mongodb_client(client) else "database")
    if full_pool:
        return database_get_by_page_with_query(client, rendered_selector)

    length = cached_length
    if length is None:
        length = database_count_query_length(client, rendered_selector)
    if pagination is None or (cyclic and (pagination.limit > length or pagination.skip + pagination.limit > length)):
        rows = database_get_by_page_with_query(client, rendered_selector, DataSourcePagination(skip=0, limit=length))
        return select_rows(rows, pagination, cyclic=cyclic)
    return database_get_by_page_with_query(client, rendered_selector, pagination)


def read_values(
    scope: SourceScope, request: VariableSourceRequest, page: DataSourcePagination | None
) -> VariableValues | None:
    """Resolve and select one variable read, or leave an unbound expression to Runtime."""
    source = request.source
    source_format, client, memstore = resolve_source(
        scope, EL_VARIABLE, source, has_selector=request.selector is not None
    )
    if is_weighted_draw(source_format):
        if request.rng is None:
            raise TypeError("Weighted values require a random source")
        path = request.descriptor_dir / source
        weighted = (
            WeightedDataSource(path, request.separator, request.rng)
            if source_format is SourceFileFormat.WEIGHTED_CSV
            else WeightedEntityDataSource(path, request.separator, request.rng, request.weight_column)
        )

        return iter(weighted.generate, object())

    draw = request.distribution.needs_whole_pool(request.unique)
    full_pool = request.materialize_full_pool or draw
    data: Iterable[object] | None
    if request.selector is not None:
        if client is None or not is_database_client(client):
            raise task_config_error(code=IssueCode.TASK_VARIABLE_SELECTOR_ONLY_DB, name=request.name)
        data = read_variable_query(
            client,
            request.selector,
            page,
            full_pool=full_pool,
            cached_length=request.known_length,
            cyclic=request.cyclic,
        )
    else:
        if source_format is None and client is None and memstore is None:
            return None
        data = _read_variable_source(request, source_format, client, memstore, page, full_pool=full_pool)

    if data is None or not draw:
        return data
    return _select_variable_pool(data, request, page)


def select_variable_values(
    data: VariableValues, request: VariableSourceRequest, page: DataSourcePagination | None
) -> VariableValues:
    """Select a page from an unpaged expression result without opening a backend."""
    if request.distribution.needs_whole_pool(request.unique):
        return _select_variable_pool(data, request, page)
    return select_row_iterator(data, page, request.cyclic)


def _select_variable_pool(
    data: VariableValues, request: VariableSourceRequest, page: DataSourcePagination | None
) -> VariableValues:
    seed = request.seed() if callable(request.seed) else request.seed
    if seed is None:
        raise TypeError("Whole-pool selection requires a distribution seed")
    return select_pool(
        data,
        page,
        distribution=request.distribution,
        cyclic=request.cyclic,
        seed=seed,
        unique=request.unique,
        label=f"<variable> '{request.name}'",
    )


def _read_variable_source(
    request: VariableSourceRequest,
    source_format: SourceFileFormat | None,
    client: RegisteredClient | None,
    memstore: MemstoreSource | None,
    pagination: DataSourcePagination | None,
    *,
    full_pool: bool,
) -> Iterable[object] | None:
    """Read one resolved file, database, or memstore variable source."""
    if source_format is not None:
        record_source_access(f"file_{source_format.name.lower()}")
        path = request.descriptor_dir / request.source
        data: Iterable[object]
        if source_format is SourceFileFormat.CSV:
            data = FileUtil.read_csv_to_dict_list(path, request.separator)
        elif source_format is SourceFileFormat.XLSX:
            data = FileUtil.read_xlsx_to_dict_list(path)
        elif source_format is SourceFileFormat.FIXED_WIDTH:
            data = FileUtil.read_fixed_width_to_dict_list(path)
        elif source_format is SourceFileFormat.JSON:
            data = FileUtil.read_json_to_list(path)
        else:
            raise invalid_source_error(code=IssueCode.SOURCE_UNSUPPORTED_FILE_TYPE, name=request.source)
        if not full_pool:
            return select_row_iterator(data, pagination, request.cyclic)
        return data

    if client is not None:
        if not is_database_client(client):
            raise invalid_source_error(
                code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED, source=request.source, name=request.name
            )
        record_source_access("mongodb" if is_mongodb_client(client) else "database")
        product_type = resolve_source_entity(request.source_entity, request.source_type, request.name)
        if product_type is None:
            return None
        if full_pool:
            return database_get_by_page_with_type(client, product_type)
        if request.cyclic:
            return select_rows(database_get_by_page_with_type(client, product_type), pagination, cyclic=True)
        return database_get_by_page_with_type(client, product_type, pagination)

    if memstore is not None:
        record_source_access("memstore")
        product_type = resolve_source_entity(request.source_entity, request.source_type, request.name)
        if full_pool:
            return memstore.get_all_data_by_type(product_type)
        return select_rows(memstore.get_data_by_type(product_type), pagination, request.cyclic)

    raise invalid_source_error(
        code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED, source=request.source, name=request.name
    )
