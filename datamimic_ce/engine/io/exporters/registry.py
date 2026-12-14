# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from collections.abc import Callable, Mapping

from datamimic_ce.engine.dsl.targets import ExportOperation, ExportTarget, parse_export_targets
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_DATABASE, EL_MONGODB
from datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants import (
    DIAGNOSTIC_EXPORTERS,
    EXPORTER_CONSOLE_EXPORTER,
    EXPORTER_CSV,
    EXPORTER_DBUNIT,
    EXPORTER_FIXED_WIDTH,
    EXPORTER_JSON,
    EXPORTER_LOG_EXPORTER,
    EXPORTER_TEST_RESULT_EXPORTER,
    EXPORTER_TXT,
    EXPORTER_XLSX,
    EXPORTER_XML,
)
from datamimic_ce.engine.io.clients.client import RegisteredClient
from datamimic_ce.engine.io.clients.operations import is_mongodb_client, is_rdbms_client
from datamimic_ce.engine.io.contracts import Exporter, SmokeExportRequest
from datamimic_ce.engine.io.exporters.core.exporter_config import ExporterConfig
from datamimic_ce.engine.io.exporters.core.exporter_context import ExporterContext
from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.database.database_exporter import DatabaseExporter
from datamimic_ce.engine.io.exporters.database.mongodb_exporter import MongoDBExporter
from datamimic_ce.engine.io.exporters.diagnostics.console_exporter import ConsoleExporter
from datamimic_ce.engine.io.exporters.diagnostics.log_exporter import LogExporter
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.exporters.formats.csv_exporter import CSVExporter
from datamimic_ce.engine.io.exporters.formats.dbunit_exporter import DbUnitExporter
from datamimic_ce.engine.io.exporters.formats.fixed_width_exporter import FixedWidthExporter
from datamimic_ce.engine.io.exporters.formats.json_exporter import JsonExporter
from datamimic_ce.engine.io.exporters.formats.txt_exporter import TXTExporter
from datamimic_ce.engine.io.exporters.formats.xlsx_exporter import XLSXExporter
from datamimic_ce.engine.io.exporters.formats.xml_exporter import XMLExporter
from datamimic_ce.errors import IssueCode, export_config_error, operation_error

_BufferedExporterFactory = Callable[[ExporterConfig, dict], UnifiedBufferedExporter]
_BUFFERED_EXPORTERS: dict[str, _BufferedExporterFactory] = {
    EXPORTER_CSV: CSVExporter,
    EXPORTER_JSON: JsonExporter,
    EXPORTER_XML: XMLExporter,
    EXPORTER_XLSX: XLSXExporter,
    EXPORTER_TXT: TXTExporter,
    EXPORTER_DBUNIT: DbUnitExporter,
    EXPORTER_FIXED_WIDTH: FixedWidthExporter,
}
_BUILTIN_EXPORTER_NAMES = (
    *_BUFFERED_EXPORTERS,
    *DIAGNOSTIC_EXPORTERS,
)


def buffered_exporter_names() -> frozenset[str]:
    """Return the registered buffered file-export target names."""

    return frozenset(_BUFFERED_EXPORTERS)


_RDBMS_OPERATIONS = (ExportOperation.UPDATE, ExportOperation.UPSERT, ExportOperation.DELETE, ExportOperation.CLEAR)
_MONGODB_OPERATIONS = (*_RDBMS_OPERATIONS, ExportOperation.DROP)


def client_export_operations() -> dict[str, list[ExportOperation]]:
    """Return a fresh catalog of explicit suffixes. A plain client name inserts."""
    return {EL_DATABASE: list(_RDBMS_OPERATIONS), EL_MONGODB: list(_MONGODB_OPERATIONS)}


def is_builtin_exporter(name: str) -> bool:
    return name in _BUILTIN_EXPORTER_NAMES


def create_exporter_list(
    setup_context: ExporterContext,
    product_name: str,
    export_uri: str | None,
    targets: list[str],
) -> tuple[list[tuple[Exporter, ExportOperation]], list[Exporter]]:
    """Build operation and ordinary exporters from the statement's target strings."""
    consumers_with_operation: list[tuple[Exporter, ExportOperation]] = []
    consumers_without_operation: list[Exporter] = []

    for target in _parse_targets(targets):
        exporter_name = target.name
        if target.suffix is not None:
            consumer_name = target.base_name
            client = setup_context.sources.find_client(consumer_name)
            allowed = _client_operations(client)
            operation = target.operation
            if operation is None or operation not in allowed:
                if operation is not None and operation.is_statement_operation:
                    raise operation_error(
                        code=IssueCode.OPERATION_INTENT_INVALID,
                        target=exporter_name,
                        reason="drop is supported only for MongoDB collections",
                        migration="use an explicit <execute> DDL statement for an RDBMS table",
                    )
                raise export_config_error(
                    code=IssueCode.EXPORT_OPERATION_UNSUPPORTED,
                    operation=target.suffix,
                    client_name=consumer_name,
                    allowed=", ".join(op.value for op in allowed),
                )
            consumer = _create_exporter_from_client(client, consumer_name)
            consumers_with_operation.append((consumer, operation))
        else:
            exporter = _get_exporter_by_name(
                setup_context, exporter_name, product_name, export_uri, target.params or {}
            )
            if exporter is not None:
                consumers_without_operation.append(exporter)

    return consumers_with_operation, consumers_without_operation


def buffered_exporters(
    setup_context: ExporterContext,
    product_name: str,
    export_uri: str | None,
    targets: tuple[str, ...],
) -> list[UnifiedBufferedExporter]:
    exporters: list[UnifiedBufferedExporter] = []
    for target in _parse_targets(targets):
        name = target.name
        if name in _BUFFERED_EXPORTERS:
            exporters.append(_buffered_exporter(setup_context, name, product_name, export_uri, target.params or {}))
    return exporters


def _parse_targets(targets: list[str] | tuple[str, ...]) -> list[ExportTarget]:
    try:
        return parse_export_targets(",".join(targets))
    except ValueError as e:
        raise export_config_error(
            code=IssueCode.EXPORT_TARGET_PARSE_FAILED, targets=", ".join(targets), error=str(e)
        ) from e


def _client_operations(client: RegisteredClient | None) -> tuple[ExportOperation, ...]:
    """Keep syntax errors ahead of client lookup errors for unresolved targets."""
    if is_rdbms_client(client):
        return _RDBMS_OPERATIONS
    if is_mongodb_client(client):
        return _MONGODB_OPERATIONS
    return tuple(ExportOperation)


def _create_exporter_from_client(client: RegisteredClient | None, client_name: str) -> Exporter:
    if is_mongodb_client(client):
        return MongoDBExporter(client)
    if is_rdbms_client(client):
        return DatabaseExporter(client)
    raise export_config_error(
        code=IssueCode.EXPORT_TARGET_NOT_FOUND,
        target=client_name,
        exporters=", ".join(_BUFFERED_EXPORTERS),
        clients="configured database clients",
    )


def _get_exporter_by_name(
    setup_context: ExporterContext,
    name: str,
    product_name: str,
    export_uri: str | None,
    exporter_params_dict: dict,
) -> Exporter | None:
    if name is None or name == "":
        return None

    if name in _BUFFERED_EXPORTERS:
        return _buffered_exporter(setup_context, name, product_name, export_uri, exporter_params_dict)

    if name == EXPORTER_CONSOLE_EXPORTER:
        return ConsoleExporter()
    if name == EXPORTER_LOG_EXPORTER:
        return LogExporter()
    if name == EXPORTER_TEST_RESULT_EXPORTER:
        exporter = setup_context.test_result_exporter
        if exporter is None:
            raise export_config_error(code=IssueCode.EXPORT_TARGET_NOT_FOUND, target=name, exporters="", clients="")
        # Test runs capture native rows after worker merge. Page delivery would also add serialized rows.
        return None if setup_context.capture_after_merge else exporter
    if (client := setup_context.sources.find_client(name)) is not None:
        return _create_exporter_from_client(client, name)
    if setup_context.memstore_manager.contain(name):
        return setup_context.memstore_manager.get_memstore(name)
    raise export_config_error(
        code=IssueCode.EXPORT_TARGET_NOT_FOUND,
        target=name,
        exporters=", ".join(_BUILTIN_EXPORTER_NAMES),
        clients=", ".join(
            [*setup_context.sources.client_names(), *setup_context.memstore_manager.get_memstores_list()]
        ),
    )


def _buffered_exporter(
    setup_context: ExporterContext,
    name: str,
    product_name: str,
    export_uri: str | None,
    exporter_params_dict: dict,
) -> UnifiedBufferedExporter:
    # The same file can be requested by aliases, multiple branches and completion.
    # A format such as JSON may produce separate extensions for different options.
    writers = setup_context.buffers.setdefault((product_name, export_uri or "", name), [])
    for options, writer in writers:
        if options == exporter_params_dict:
            return writer

    config = ExporterConfig(
        product_name=product_name,
        chunk_size=exporter_params_dict.get("chunk_size"),
        encoding=exporter_params_dict.get("encoding"),
        export_uri=export_uri,
        default_encoding=setup_context.settings.encoding,
        default_separator=setup_context.settings.separator,
        default_line_separator=setup_context.settings.line_separator,
        descriptor_dir=setup_context.settings.descriptor_dir,
        task_id=setup_context.task_id,
        use_mp=setup_context.settings.multiprocess,
        buffer_root=setup_context.settings.buffer_root,
    )
    exporter = _BUFFERED_EXPORTERS[name](config, exporter_params_dict)
    if any(writer.get_file_extension() == exporter.get_file_extension() for _, writer in writers):
        raise export_config_error(
            code=IssueCode.EXPORT_TARGET_PARSE_FAILED,
            targets=name,
            error=f"Conflicting options for the same {name} output. Use one configuration per output.",
        )
    writers.append((exporter_params_dict, exporter))
    return exporter


def capture_test_results(
    setup_context: ExporterContext,
    products: Mapping[str, list[dict[str, object]]],
) -> None:
    """Capture after worker merge so SP and MP expose the same product set."""
    exporter = setup_context.test_result_exporter
    if not isinstance(exporter, TestResultExporter):
        raise TypeError("Test capture requires TestResultExporter")
    for product_name, product_rows in products.items():
        exporter.consume((product_name, product_rows))


def smoke_export(request: SmokeExportRequest) -> int:
    """Run one bounded buffered export for an authoring smoke check."""
    params = request.params
    rows = request.rows
    chunk_size = params.get("chunk_size")
    if chunk_size is not None and not isinstance(chunk_size, int):
        raise TypeError("chunk_size target option must be an integer")
    encoding = params.get("encoding")
    if encoding is not None and not isinstance(encoding, str):
        raise TypeError("encoding target option must be a string")

    config = ExporterConfig(
        product_name=request.basename,
        chunk_size=chunk_size,
        encoding=encoding,
        export_uri=None,
        track_serialized_rows=True,
        default_encoding="utf-8",
        default_separator=request.default_separator,
        default_line_separator=request.default_line_separator,
        descriptor_dir=request.descriptor_dir,
        task_id=request.task_id,
        use_mp=False,
    )
    exporter = _BUFFERED_EXPORTERS[request.exporter_name](config, dict(params))
    state_manager = ExporterStateManager(worker_id=1)
    exporter.consume((request.basename, rows), request.full_name, state_manager)
    exporter.finalize_chunks(1)
    return exporter.count_buffered_rows(1)
