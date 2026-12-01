"""Runtime-facing data-source and client boundary."""

from collections.abc import Callable

from datamimic_ce.engine.io.clients.client import Client, RegisteredClient
from datamimic_ce.engine.io.clients.operations import (
    clone_client_for_include,
    count_query_length,
    create_mongodb_client,
    create_rdbms_client,
    database_count_table_length,
    database_get_by_page_with_query,
    dispose_client_engine,
    execute_sql_script,
    is_database_client,
    planned_create_table_ddl,
    rdbms_client_dbms,
    rdbms_get_current_sequence_number,
    rdbms_increase_sequence_number,
    rdbms_reserve_sequence_block,
    uses_mysql_sequence_storage,
)
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import (
    MongoDBConnectionConfig,
    MongoDBConnectionValues,
)
from datamimic_ce.engine.io.connection_config.properties import load_connection_profile
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig, sqlite_database_path
from datamimic_ce.engine.io.contracts import (
    ColumnKind,
    DataSourcePagination,
    Exporter,
    MemstoreSource,
    RandomRowsByColumnsClient,
    SmokeExportRequest,
    column_accepts,
    column_kind_of_type,
)
from datamimic_ce.engine.io.data_sources.boundary.entities import resolve_source_entity
from datamimic_ce.engine.io.data_sources.boundary.models import (
    CountSourceRequest,
    GenerateFileSource,
    GenerateFileSourceRequest,
    VariableSourceRequest,
)
from datamimic_ce.engine.io.data_sources.chunk_reader import ChunkSourceWindow
from datamimic_ce.engine.io.data_sources.router import (
    SourceAccessCapture,
    count_source,
    read_generate_database_source,
    read_generate_file_source,
    read_generate_memstore_source,
    read_nested_key_source,
    read_reference_rows,
    select_reference_rows,
    window_nested_key_rows,
)
from datamimic_ce.engine.io.data_sources.selection import (
    get_distributed_data,
    get_unique_data,
    select_row_iterator,
    unique_value_iter,
)
from datamimic_ce.engine.io.data_sources.variable import read_variable_query, read_variable_source
from datamimic_ce.engine.io.data_sources.weighted_data_source import WeightedDataSource
from datamimic_ce.engine.io.data_sources.weighted_entity_data_source import WeightedEntityDataSource
from datamimic_ce.engine.io.exporters.core.exporter_context import ExporterContext, MemstoreProvider
from datamimic_ce.engine.io.exporters.core.routing import (
    has_mongodb_upsert_target,
    resolve_target_entity,
)
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.exporters.lifecycle import (
    cleanup_exporter_chunks,
    create_exporter_buffer_root,
    finalize_exporter_chunks,
    normalize_exporter_error_cause_for_transport,
    publish_exported_artifacts,
)
from datamimic_ce.engine.io.exporters.registry import (
    buffered_exporter_names,
    capture_test_results,
    consume_memstore_target,
    smoke_export,
)
from datamimic_ce.engine.io.exporters.session import ExportSession
from datamimic_ce.engine.io.failures import normalize_error_cause_for_transport
from datamimic_ce.engine.io.memstore import Memstore
from datamimic_ce.errors import SourceOutsideProjectError


def sqlite_uri_path(database: str) -> str:
    from datamimic_ce.engine.io.clients.rdbms_client import sqlite_uri_path as resolve

    return resolve(database)


def check_sqlite_attach(name: str) -> None:
    from datamimic_ce.engine.io.clients.rdbms_client import check_sqlite_attach as check

    check(name)


def sqlite_authorizer(
    check: Callable[[str], None], refusal: list[SourceOutsideProjectError]
) -> Callable[[int, str | None, str | None, str | None, str | None], int]:
    from datamimic_ce.engine.io.clients.rdbms_client import sqlite_authorizer as make_authorizer

    return make_authorizer(check, refusal)


__all__ = [
    "check_sqlite_attach",
    "sqlite_authorizer",
    "sqlite_uri_path",
    "SourceAccessCapture",
    "sqlite_database_path",
    "normalize_error_cause_for_transport",
    "normalize_exporter_error_cause_for_transport",
    "Client",
    "ColumnKind",
    "column_accepts",
    "column_kind_of_type",
    "clone_client_for_include",
    "RegisteredClient",
    "ChunkSourceWindow",
    "DataSourcePagination",
    "ExporterContext",
    "Exporter",
    "ExportSession",
    "capture_test_results",
    "cleanup_exporter_chunks",
    "create_exporter_buffer_root",
    "consume_memstore_target",
    "finalize_exporter_chunks",
    "MongoDBConnectionConfig",
    "MongoDBConnectionValues",
    "load_connection_profile",
    "MemstoreSource",
    "RandomRowsByColumnsClient",
    "MemstoreProvider",
    "Memstore",
    "RdbmsConnectionConfig",
    "SmokeExportRequest",
    "CountSourceRequest",
    "GenerateFileSource",
    "GenerateFileSourceRequest",
    "VariableSourceRequest",
    "TestResultExporter",
    "WeightedDataSource",
    "WeightedEntityDataSource",
    "buffered_exporter_names",
    "publish_exported_artifacts",
    "count_query_length",
    "count_source",
    "create_mongodb_client",
    "create_rdbms_client",
    "get_distributed_data",
    "get_unique_data",
    "has_mongodb_upsert_target",
    "database_count_table_length",
    "database_get_by_page_with_query",
    "dispose_client_engine",
    "execute_sql_script",
    "is_database_client",
    "rdbms_client_dbms",
    "planned_create_table_ddl",
    "resolve_source_entity",
    "read_nested_key_source",
    "read_generate_database_source",
    "read_generate_file_source",
    "read_generate_memstore_source",
    "read_reference_rows",
    "read_variable_query",
    "read_variable_source",
    "select_reference_rows",
    "select_row_iterator",
    "resolve_target_entity",
    "rdbms_get_current_sequence_number",
    "rdbms_increase_sequence_number",
    "rdbms_reserve_sequence_block",
    "smoke_export",
    "window_nested_key_rows",
    "uses_mysql_sequence_storage",
    "unique_value_iter",
]
