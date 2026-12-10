"""Data access, named database commands and exporter operations."""

import sqlite3
from collections.abc import Callable

from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.commands import check_sequence_source, execute_sql_script, reserve_sequence_block
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import (
    MongoDBConnectionConfig,
    MongoDBConnectionValues,
)
from datamimic_ce.engine.io.connection_config.properties import load_connection_profile
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig, sqlite_database_path
from datamimic_ce.engine.io.contracts import (
    ColumnKind,
    DataSourcePagination,
    ExecutedExport,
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
    GenerateSourceRequest,
    GenerateSourceRows,
    NamedQuery,
    NamedTable,
    NestedSourceRequest,
    ReferenceSourceRequest,
    VariableSourceRequest,
)
from datamimic_ce.engine.io.data_sources.router import (
    SourceAccessCapture,
    count_source,
    read_nested,
    read_reference,
    read_rows,
)
from datamimic_ce.engine.io.data_sources.selection import (
    get_distributed_data,
    get_unique_data,
    select_row_iterator,
    unique_value_iter,
)
from datamimic_ce.engine.io.data_sources.variable import read_values
from datamimic_ce.engine.io.exporters.core.exporter_context import ExportSettings, MemstoreProvider
from datamimic_ce.engine.io.exporters.core.routing import (
    TargetFacts,
    describe_targets,
)
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.exporters.lifecycle import (
    cleanup_exporter_chunks,
    complete_exports,
)
from datamimic_ce.engine.io.exporters.registry import (
    buffered_exporter_names,
    smoke_export,
    validate_client_declaration,
)
from datamimic_ce.engine.io.exporters.session import ExportSession, PreparedPage, deliver_products, open_exports
from datamimic_ce.engine.io.failures import normalize_error_cause_for_transport
from datamimic_ce.engine.io.memstore import Memstore, create_memstore, read_memstore_rows
from datamimic_ce.engine.io.source_scope import (
    ClientConfig,
    MemstoreLookup,
    ParentClientLookup,
    SourceBindings,
    SourceScope,
    open_sources,
    prepare_worker_transfer,
    restore_client_reference,
    restore_worker_sources,
)


def sqlite_uri_path(database: str) -> str:
    from datamimic_ce.engine.io.clients.rdbms_client import sqlite_uri_path as resolve

    return resolve(database)


def guard_connection(connection: sqlite3.Connection, check_attachment: Callable[[str], None]) -> None:
    from datamimic_ce.engine.io.clients.rdbms_client import guard_connection as install

    install(connection, check_attachment)


__all__ = [
    "ClientConfig",
    "MemstoreLookup",
    "ParentClientLookup",
    "SourceBindings",
    "SourceScope",
    "open_sources",
    "prepare_worker_transfer",
    "restore_client_reference",
    "restore_worker_sources",
    "validate_client_declaration",
    "guard_connection",
    "sqlite_uri_path",
    "SourceAccessCapture",
    "sqlite_database_path",
    "normalize_error_cause_for_transport",
    "ColumnKind",
    "column_accepts",
    "column_kind_of_type",
    "RegisteredClient",
    "DataSourcePagination",
    "ExportSettings",
    "Exporter",
    "ExecutedExport",
    "ExportSession",
    "PreparedPage",
    "deliver_products",
    "open_exports",
    "cleanup_exporter_chunks",
    "complete_exports",
    "MongoDBConnectionConfig",
    "MongoDBConnectionValues",
    "load_connection_profile",
    "MemstoreSource",
    "RandomRowsByColumnsClient",
    "MemstoreProvider",
    "Memstore",
    "create_memstore",
    "read_memstore_rows",
    "RdbmsConnectionConfig",
    "SmokeExportRequest",
    "CountSourceRequest",
    "GenerateSourceRows",
    "GenerateSourceRequest",
    "NamedQuery",
    "NamedTable",
    "NestedSourceRequest",
    "ReferenceSourceRequest",
    "TargetFacts",
    "VariableSourceRequest",
    "TestResultExporter",
    "buffered_exporter_names",
    "count_source",
    "describe_targets",
    "read_nested",
    "read_reference",
    "read_rows",
    "read_values",
    "get_distributed_data",
    "get_unique_data",
    "execute_sql_script",
    "check_sequence_source",
    "reserve_sequence_block",
    "resolve_source_entity",
    "select_row_iterator",
    "smoke_export",
    "unique_value_iter",
]
