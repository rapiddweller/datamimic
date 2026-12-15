# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file in the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import TypedDict

from datamimic_ce.engine.dsl.targets import EffectiveTargets, ExportOperation, TableDeclaration, plain_target_names
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.clients.operations import planned_create_table_ddl
from datamimic_ce.engine.io.contracts import ColumnKind, ExecutedExport, Exporter, ExportMetadata
from datamimic_ce.engine.io.exporters.core.exporter_context import ExporterContext, ExportSettings, MemstoreProvider
from datamimic_ce.engine.io.exporters.core.exporter_state_manager import ExporterStateManager
from datamimic_ce.engine.io.exporters.core.product import (
    ExportProduct,
    PlainProduct,
    ProductInput,
    RoutedProduct,
    as_product,
)
from datamimic_ce.engine.io.exporters.core.serialization import convert_xml_dict_to_json_dict
from datamimic_ce.engine.io.exporters.core.unified_buffered_exporter import UnifiedBufferedExporter
from datamimic_ce.engine.io.exporters.database.database_exporter import DatabaseExporter
from datamimic_ce.engine.io.exporters.database.mongodb_exporter import MongoDBExporter
from datamimic_ce.engine.io.exporters.database.table import check_table_columns, infer_table_columns
from datamimic_ce.engine.io.exporters.diagnostics.console_exporter import ConsoleExporter
from datamimic_ce.engine.io.exporters.diagnostics.log_exporter import LogExporter
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.io.exporters.formats.xml_exporter import XMLExporter
from datamimic_ce.engine.io.exporters.registry import (
    capture_test_results,
    create_exporter_list,
)
from datamimic_ce.engine.io.memstore import Memstore
from datamimic_ce.engine.io.source_scope import SourceScope
from datamimic_ce.errors import IssueCode, is_user_error, operation_error

logger = logging.getLogger("DATAMIMIC")


class _ProductExporters(TypedDict):
    with_operation: list[tuple[Exporter, ExportOperation]]
    without_operation: list[Exporter]


@dataclass(frozen=True)
class PreparedPage:
    _session: "ExportSession"
    _full_name: str
    _exporters: _ProductExporters
    _product: ExportProduct[object]
    _rows: list[dict[str, object]]

    def children_first(self) -> bool:
        return any(operation is ExportOperation.DELETE for _, operation in self._exporters["with_operation"])


class ExportSession:
    """Own exporter registration and page dispatch for one generation worker."""

    def __init__(self, worker_id: int | None, context: ExporterContext) -> None:
        self._context = context
        self._state_manager = ExporterStateManager(1 if worker_id is None else worker_id)
        self._registrations: dict[tuple[str, ExecutedExport], tuple[str, _ProductExporters]] = {}

    def register(
        self,
        full_name: str,
        execution_id: str,
        product_name: str,
        export_uri: str | None,
        targets: EffectiveTargets,
    ) -> ExecutedExport:
        export = ExecutedExport(product_name, export_uri, tuple(sorted(targets)))
        key = (execution_id, export)
        if key not in self._registrations:
            with_operation, without_operation = create_exporter_list(
                self._context, product_name, export_uri, list(targets)
            )
            self._registrations[key] = (
                full_name,
                {"with_operation": with_operation, "without_operation": without_operation},
            )
        return export

    def table_pages(
        self,
        execution_id: str,
        export: ExecutedExport,
        table: TableDeclaration,
        planned_clients: tuple[tuple[str, Dbms, str | None], ...],
    ) -> "TablePages":
        """Each invocation gets its own schema, even when exporters are reused."""
        return TablePages(self, execution_id, export, table, planned_clients)

    def create_tables(
        self,
        execution_id: str,
        export: ExecutedExport,
        entity: str,
        columns: tuple[tuple[str, ColumnKind], ...],
        primary_key: tuple[str, ...],
        planned_clients: tuple[tuple[str, Dbms, str | None], ...],
    ) -> list[tuple[str, str, str]]:
        """Create the createTable table through each database (RDBMS) exporter of the product, before its first row."""
        _, exporters = self._registrations[execution_id, export]
        database = [
            exporter
            for exporter in (
                *(exporter for exporter, _ in exporters["with_operation"]),
                *exporters["without_operation"],
            )
            if isinstance(exporter, DatabaseExporter)
        ]
        for exporter in database:
            exporter.ensure_table(entity, columns, primary_key)
        return [
            (client, entity, planned_create_table_ddl(dbms, entity, columns, primary_key, schema))
            for client, dbms, schema in planned_clients
        ]

    def prepare_page(
        self,
        execution_id: str,
        export: ExecutedExport,
        product_name: str,
        rows: list[dict[str, object]],
        metadata: ExportMetadata,
    ) -> PreparedPage:
        json_rows = [convert_xml_dict_to_json_dict(row) for row in rows]
        json_product = (
            RoutedProduct(product_name, json_rows, metadata) if metadata else PlainProduct(product_name, json_rows)
        )
        full_name, exporters = self._registrations[execution_id, export]
        return PreparedPage(self, full_name, exporters, json_product, rows)

    def dispatch_page(self, page: PreparedPage, statement_operation: bool = False) -> None:
        if page._session is not self:
            raise ValueError("Prepared page belongs to a different export session")
        consume_exporters(
            page._product,
            page._rows,
            page._full_name,
            page._exporters["with_operation"],
            page._exporters["without_operation"],
            self._state_manager,
            statement_operation,
        )


@dataclass
class TablePages:
    """Check a single invocation's pages before dispatch. Empty pages never trigger DDL."""

    _session: ExportSession
    _execution_id: str
    _export: ExecutedExport
    _table: TableDeclaration
    _planned_clients: tuple[tuple[str, Dbms, str | None], ...]
    # A valid table always contains its primary key. Only the first successful page fills this mapping.
    _columns: dict[str, ColumnKind] = field(default_factory=dict, init=False)

    def prepare(self, rows: list[dict[str, object]]) -> list[tuple[str, str, str]]:
        if not rows:
            return []
        if self._columns:
            check_table_columns(self._table.entity, self._columns, rows)
            return []
        columns = infer_table_columns(self._table, rows)
        planned = self._session.create_tables(
            self._execution_id,
            self._export,
            self._table.entity,
            columns,
            self._table.primary_key,
            self._planned_clients,
        )
        self._columns.update(columns)
        return planned


def open_exports(
    worker_id: int | None,
    sources: SourceScope,
    settings: ExportSettings,
    stores: MemstoreProvider,
    capture: TestResultExporter | None,
    *,
    capture_after_merge: bool = False,
) -> ExportSession:
    return ExportSession(
        worker_id, ExporterContext(sources, settings, stores, capture, capture_after_merge=capture_after_merge)
    )


def deliver_products(
    scope: ExportSession,
    capture: Mapping[str, list[dict[str, object]]] | None,
    stores: Iterable[tuple[str, EffectiveTargets, list[dict[str, object]]]],
) -> None:
    if capture is not None:
        capture_test_results(scope._context, capture)
    memstores = scope._context.memstore_manager
    for entity, targets, rows in stores:
        for target in sorted(plain_target_names(targets).values()):
            if memstores.contain(target):
                exporter = memstores.get_memstore(target)
                if not isinstance(exporter, Memstore):
                    raise TypeError("Memstore target requires Memstore exporter")
                exporter.consume((entity, rows))
                break


def consume_exporters(
    json_product: ProductInput[object],
    xml_rows: list[dict[str, object]],
    full_name: str,
    exporters_with_operation: list[tuple[Exporter, ExportOperation]],
    exporters_without_operation: list[Exporter],
    exporter_state_manager: ExporterStateManager,
    statement_operation: bool = False,
) -> None:
    """Dispatch one product page to its already-constructed exporters.

    ``clear`` and ``drop`` run only for a source-free statement operation (``statement_operation=True``). Reached
    by row dispatch, for example through a target spelled ``db.clear()`` beside a count, they would repeat for
    every page, so they fail closed instead."""
    page = as_product(json_product)
    for exporter, operation in exporters_with_operation:
        if operation.is_statement_operation and not statement_operation:
            raise operation_error(
                code=IssueCode.OPERATION_INTENT_INVALID,
                target=operation.value,
                reason=f"{operation.value} runs only as a source-free one-time statement, not for generated rows",
                migration="write the target as clientId.clear or clientId.drop on a <generate> with only targetEntity",
            )
        if not isinstance(exporter, DatabaseExporter | MongoDBExporter):
            raise ValueError(f"Exporter does not support operation: {exporter}.{operation}")
        if isinstance(exporter, MongoDBExporter) and operation is ExportOperation.UPSERT:
            page = as_product(exporter.upsert(product=page))
        elif operation is ExportOperation.UPDATE:
            exporter.update(page)
        elif operation is ExportOperation.UPSERT:
            exporter.upsert(page)
        elif operation is ExportOperation.DELETE:
            exporter.delete(page)
        elif operation is ExportOperation.CLEAR:
            exporter.clear_target(page)
        elif operation is ExportOperation.DROP and isinstance(exporter, MongoDBExporter):
            exporter.drop_target(page)
        else:
            raise ValueError(f"Exporter does not support operation: {exporter}.{operation}")

    for exporter in exporters_without_operation:
        try:
            if isinstance(exporter, Memstore):
                continue
            if isinstance(exporter, XMLExporter):
                exporter.consume((page.name, xml_rows), full_name, exporter_state_manager)
            elif isinstance(exporter, UnifiedBufferedExporter):
                exporter.consume(page, full_name, exporter_state_manager)
            elif isinstance(
                exporter,
                ConsoleExporter | DatabaseExporter | MongoDBExporter | LogExporter | TestResultExporter,
            ):
                exporter.consume(page)
            else:
                raise TypeError(f"Unsupported exporter type: {type(exporter).__name__}")
        except Exception as e:
            if is_user_error(e):
                raise
            logger.error(f"Error in exporter {type(exporter).__name__}: {str(e)}")
            raise ValueError(f"Error in exporter {type(exporter).__name__}: {e}") from e
