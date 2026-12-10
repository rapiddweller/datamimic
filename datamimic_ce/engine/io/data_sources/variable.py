"""IO operations for variable source reads."""

from __future__ import annotations

from collections.abc import Iterable

from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_VARIABLE
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat, source_file_format_for
from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.operations import (
    database_count_query_length,
    database_get_by_page_with_query,
    database_get_by_page_with_type,
    is_database_client,
    is_mongodb_client,
)
from datamimic_ce.engine.io.contracts import DataSourcePagination, MemstoreSource
from datamimic_ce.engine.io.data_sources.boundary.entities import resolve_source_entity
from datamimic_ce.engine.io.data_sources.boundary.models import VariableSourceRequest
from datamimic_ce.engine.io.data_sources.router import record_source_access
from datamimic_ce.engine.io.data_sources.selection import (
    get_distributed_data,
    get_unique_data,
    select_row_iterator,
    select_rows,
)
from datamimic_ce.engine.io.data_sources.weighted_data_source import WeightedDataSource
from datamimic_ce.engine.io.data_sources.weighted_entity_data_source import WeightedEntityDataSource
from datamimic_ce.engine.io.files.readers import FileUtil
from datamimic_ce.engine.io.source_scope import SourceScope
from datamimic_ce.errors import IssueCode, invalid_source_error, task_config_error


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
) -> Iterable[object] | None:
    """Resolve and select one variable read, or leave an unbound expression to Runtime."""
    source = request.source
    source_format = source_file_format_for(EL_VARIABLE, source)
    if source_format in {SourceFileFormat.WEIGHTED_ENTITY_CSV, SourceFileFormat.WEIGHTED_CSV}:
        if request.rng is None:
            raise TypeError("Weighted values require a random source")
        path = request.descriptor_dir / source
        weighted = (
            WeightedDataSource(path, request.separator, request.rng)
            if source_format is SourceFileFormat.WEIGHTED_CSV
            else WeightedEntityDataSource(path, request.separator, request.rng, request.weight_column)
        )

        return iter(weighted.generate, object())

    data: Iterable[object] | None
    if request.selector is not None:
        client = scope._clients.get(source)
        if client is None or not is_database_client(client):
            raise task_config_error(code=IssueCode.TASK_VARIABLE_SELECTOR_ONLY_DB, name=request.name)
        data = read_variable_query(
            client,
            request.selector,
            page,
            full_pool=request.materialize_full_pool,
            cached_length=request.known_length,
            cyclic=request.cyclic,
        )
    else:
        client = scope._clients.get(source) if source_format is None else None
        memstore = scope.memstores(source) if source_format is None and client is None else None
        if source_format is None and client is None and memstore is None:
            return None
        data = _read_variable_source(request, source_format, client, memstore, page)

    if data is None or not request.distribution.needs_whole_pool(request.unique):
        return data
    seed = request.seed() if callable(request.seed) else request.seed
    if seed is None:
        raise TypeError("Whole-pool selection requires a distribution seed")
    if request.unique:
        return get_unique_data(data, page, seed, f"<variable> '{request.name}'")
    return get_distributed_data(data, page, request.cyclic, seed, request.distribution)


def _read_variable_source(
    request: VariableSourceRequest,
    source_format: SourceFileFormat | None,
    client: RegisteredClient | None,
    memstore: MemstoreSource | None,
    pagination: DataSourcePagination | None,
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
        if not request.materialize_full_pool:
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
        if request.materialize_full_pool:
            return database_get_by_page_with_type(client, product_type)
        if request.cyclic:
            return select_rows(database_get_by_page_with_type(client, product_type), pagination, cyclic=True)
        return database_get_by_page_with_type(client, product_type, pagination)

    if memstore is not None:
        record_source_access("memstore")
        product_type = resolve_source_entity(request.source_entity, request.source_type, request.name)
        if request.materialize_full_pool:
            return memstore.get_all_data_by_type(product_type)
        return select_rows(memstore.get_data_by_type(product_type), pagination, request.cyclic)

    raise invalid_source_error(
        code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED, source=request.source, name=request.name
    )
