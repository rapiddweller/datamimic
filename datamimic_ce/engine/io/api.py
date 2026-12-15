"""Data access, named database commands and exporter operations."""

import sqlite3
from collections.abc import Callable

from datamimic_ce.engine.dsl.model.setup.database_model import DatabaseModel
from datamimic_ce.engine.dsl.model.setup.mongodb_model import MongoDBModel
from datamimic_ce.engine.io.clients.commands import check_sequence_source, execute_sql_script, reserve_sequence_block
from datamimic_ce.engine.io.connection_config.mongodb_connection_config import (
    MongoDBConnectionConfig as _MongoDBConnectionConfig,
)
from datamimic_ce.engine.io.connection_config.properties import load_connection_profile
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import (
    RdbmsConnectionConfig as _RdbmsConnectionConfig,
)
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import sqlite_database_path
from datamimic_ce.engine.io.contracts import (
    ColumnKind,
    DataSourcePagination,
    Exporter,
    MemstoreSource,
    column_accepts,
    column_kind_of_type,
)
from datamimic_ce.engine.io.data_sources.boundary.models import (
    CountSourceRequest,
    GenerateSourceRequest,
    GenerateSourceRows,
    NamedQuery,
    NamedTable,
    NestedSourceRequest,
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
    get_weighted_data,
    select_generate_pool,
    select_pool,
    select_row_iterator,
    select_rows,
    unique_value_iter,
)
from datamimic_ce.engine.io.data_sources.variable import VariableValues, read_values, select_variable_values
from datamimic_ce.engine.io.exporters.core.exporter_context import ExportSettings, MemstoreProvider, new_export_settings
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
    client_export_operations,
    is_builtin_exporter,
    smoke_export,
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
from datamimic_ce.errors import DescriptorLocation, IssueCode, client_config_error


def prepare_client_config(
    declaration: DatabaseModel | MongoDBModel,
    *,
    read_queries_only: bool = False,
    location: DescriptorLocation | None = None,
) -> ClientConfig:
    """Normalize a resolved client declaration for a later source-binding checkpoint."""
    config: ClientConfig
    if isinstance(declaration, DatabaseModel):
        kind = "database"
        config = _RdbmsConnectionConfig(**(declaration.model_dump() | {"read_queries_only": read_queries_only}))
        if location is not None:
            config.set_descriptor_location(location)
    else:
        kind = "mongodb"
        config = _MongoDBConnectionConfig(**declaration.model_dump())

    if is_builtin_exporter(declaration.id):
        raise client_config_error(
            code=IssueCode.CLIENT_PREFLIGHT_INVALID_CONFIGURATION,
            client_id=declaration.id,
            kind=kind,
            reason=f"the id '{declaration.id}' is a built-in exporter name; rename the client",
        )
    return config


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
    "prepare_client_config",
    "guard_connection",
    "sqlite_uri_path",
    "SourceAccessCapture",
    "sqlite_database_path",
    "normalize_error_cause_for_transport",
    "ColumnKind",
    "column_accepts",
    "column_kind_of_type",
    "DataSourcePagination",
    "ExportSettings",
    "new_export_settings",
    "Exporter",
    "ExportSession",
    "PreparedPage",
    "deliver_products",
    "open_exports",
    "cleanup_exporter_chunks",
    "complete_exports",
    "load_connection_profile",
    "MemstoreSource",
    "MemstoreProvider",
    "Memstore",
    "create_memstore",
    "read_memstore_rows",
    "CountSourceRequest",
    "GenerateSourceRows",
    "GenerateSourceRequest",
    "NamedQuery",
    "NamedTable",
    "NestedSourceRequest",
    "TargetFacts",
    "VariableSourceRequest",
    "TestResultExporter",
    "buffered_exporter_names",
    "client_export_operations",
    "count_source",
    "describe_targets",
    "read_nested",
    "read_reference",
    "read_rows",
    "VariableValues",
    "read_values",
    "select_variable_values",
    "select_generate_pool",
    "select_pool",
    "get_weighted_data",
    "execute_sql_script",
    "check_sequence_source",
    "reserve_sequence_block",
    "select_row_iterator",
    "select_rows",
    "smoke_export",
    "unique_value_iter",
]
