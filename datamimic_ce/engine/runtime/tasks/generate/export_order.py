# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import META_SELECTOR, META_TARGET_ENTITY, META_TYPE, GenerateStatement
from datamimic_ce.engine.io.api import ExportSession
from datamimic_ce.engine.io.contracts import ExportMetadata
from datamimic_ce.engine.runtime.contexts.products import NestedExport


def export_product_by_page(
    export: NestedExport,
    export_session: ExportSession,
    statement_operation: bool = False,
    *,
    dispatched: set[GenerateStatement] | None = None,
) -> None:
    """Dispatch an already-registered product and order its child pages around it."""
    stmt = export.statement
    declaration = stmt.export_declaration
    metadata: ExportMetadata = {}
    if declaration.target_entity:
        metadata[META_TARGET_ENTITY] = declaration.target_entity
    if selector := stmt.source_declaration.selector:
        metadata[META_SELECTOR] = selector
    if declaration.entity_type:
        metadata[META_TYPE] = declaration.entity_type
    prepared = export_session.prepare_page(str(id(stmt)), export.export, stmt.name, export.rows, metadata)
    children_first = prepared.children_first()
    if children_first:
        for child in export.children:
            export_product_by_page(child, export_session, dispatched=dispatched)

    export_session.dispatch_page(prepared, statement_operation)
    if dispatched is not None:
        dispatched.add(stmt)

    if not children_first:
        for child in export.children:
            export_product_by_page(child, export_session, dispatched=dispatched)
