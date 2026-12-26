# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project bounded static field-impact evidence without reading files or executing scripts."""

from __future__ import annotations

from collections import deque

from datamimic_ce.authoring.domain.field_impact import (
    AcceptanceReferenceKind,
    ExecuteScriptStatus,
    FieldImpactAcceptanceReference,
    FieldImpactMemstorePassthrough,
    FieldImpactOutcome,
    FieldImpactPythonReference,
    FieldImpactResult,
    FieldImpactUnresolved,
    FieldImpactXmlReference,
    MemstoreEdge,
    MemstorePropagation,
)
from datamimic_ce.authoring.domain.model_facts import Declaration, ModelFacts
from datamimic_ce.authoring.domain.model_overview import (
    STALE_DECLARATION,
    EndpointKind,
    OverviewDiagnostic,
    OverviewField,
)
from datamimic_ce.authoring.domain.script_semantics import scan_expression_fields, scan_python_script_for_fields

_UNRESOLVED_INCLUDE_CODE = "unknown_include"
_DIRECT_FIELD_TAGS = frozenset({"key", "id", "nestedKey", "array", "list", "attribute"})


def _parse_field_path(field_path: str | None) -> tuple[str, ...] | None:
    if field_path is None:
        return None
    parts = tuple(field_path.split("."))
    return parts if all(part and part == part.strip() for part in parts) else None


def _select_declaration(
    products: list[Declaration],
    product: str,
    path_parts: tuple[str, ...] | None,
) -> tuple[OverviewField | None, list[OverviewDiagnostic]]:
    diagnostics: list[OverviewDiagnostic] = []
    if path_parts is None:
        return None, diagnostics
    matches = [field for item in products for field in item.fields_at((product, *path_parts))]
    if len(matches) == 1:
        return matches[0], diagnostics
    if len(matches) > 1:
        diagnostics.append(
            OverviewDiagnostic(
                code="ambiguous_field",
                location=matches[0].location,
                message=f"{len(matches)} declarations match `{product}.{'.'.join(path_parts)}`.",
            )
        )
        return None, diagnostics
    diagnostics.append(OverviewDiagnostic(code="field_not_found"))
    return None, diagnostics


def _direct_xml_refs(
    product: str,
    declaration: OverviewField | None,
    target_names: frozenset[str],
    facts: ModelFacts,
) -> tuple[tuple[FieldImpactXmlReference, ...], tuple[FieldImpactUnresolved, ...]]:
    if not facts.impact_facts or not target_names:
        return (), ()
    refs: list[FieldImpactXmlReference] = []
    unresolved: list[FieldImpactUnresolved] = []
    for site in facts.impact_facts.xml_expressions:
        if site.product != product:
            continue
        if declaration is not None and site.field_path == declaration.path:
            continue
        scan = scan_expression_fields(site.expression)
        if scan.unresolved_reason is not None:
            unresolved.append(
                FieldImpactUnresolved(
                    file=site.file,
                    line=site.line,
                    kind="opaque_expression",
                    reason=scan.unresolved_reason,
                )
            )
        if not (scan.field_names & target_names):
            continue
        refs.append(
            FieldImpactXmlReference(
                file=site.file,
                line=site.line,
                product=product,
                element_tag=site.element_tag,
                attribute=site.attribute,
                name=site.name,
                expression=site.expression,
            )
        )
    return tuple(refs), tuple(unresolved)


def _walk_memstore_consumers(
    root_product: str,
    edges: tuple[MemstoreEdge, ...],
) -> tuple[tuple[MemstoreEdge, tuple[str, ...]], ...]:
    """BFS downstream memstore consumers; variable reads do not re-export the upstream row schema."""
    by_source: dict[str, list[MemstoreEdge]] = {}
    for edge in edges:
        by_source.setdefault(edge.source_entity, []).append(edge)

    results: list[tuple[MemstoreEdge, tuple[str, ...]]] = []
    seen_edges: set[tuple[str, str, int | None, str | None]] = set()
    expanded_products: set[str] = {root_product}
    queue: deque[tuple[str, tuple[str, ...]]] = deque([(root_product, (root_product,))])

    while queue:
        source_product, chain = queue.popleft()
        for edge in by_source.get(source_product, ()):
            key = (edge.consumer_product, edge.location.file, edge.location.line, edge.variable_name)
            if key in seen_edges:
                continue
            seen_edges.add(key)
            results.append((edge, chain))
            if edge.variable_name is None and edge.consumer_product not in expanded_products:
                expanded_products.add(edge.consumer_product)
                queue.append((edge.consumer_product, (*chain, edge.consumer_product)))
    return tuple(results)


def _collect_acceptance_references(
    root_product: str,
    passthrough_products: frozenset[str],
    target_names: frozenset[str],
    facts: ModelFacts,
) -> tuple[tuple[FieldImpactAcceptanceReference, ...], tuple[FieldImpactUnresolved, ...]]:
    refs: list[FieldImpactAcceptanceReference] = []
    unresolved: list[FieldImpactUnresolved] = []
    scope_products = frozenset({root_product, *passthrough_products})
    seen: set[tuple[AcceptanceReferenceKind, str, str]] = set()

    def add(
        kind: AcceptanceReferenceKind,
        prod: str,
        pointer: str,
        *,
        field: str | None = None,
        condition: str | None = None,
    ) -> None:
        key = (kind, prod, pointer)
        if key in seen:
            return
        seen.add(key)
        refs.append(
            FieldImpactAcceptanceReference(
                kind=kind,
                product=prod,
                pointer=pointer,
                field=field,
                condition=condition,
                via_passthrough=prod != root_product,
            )
        )

    for ident in facts.acceptance.identifiers:
        if ident.product in scope_products and (not target_names or ident.field in target_names):
            add(AcceptanceReferenceKind.PRODUCT_ROLE, ident.product, ident.pointer, field=ident.field)
        for extra in ident.additional_fields:
            if ident.product in scope_products and (not target_names or extra in target_names):
                add(AcceptanceReferenceKind.PRODUCT_ROLE, ident.product, ident.pointer, field=extra)

    for fk in facts.acceptance.foreign_keys:
        if fk.product in scope_products and (not target_names or fk.field in target_names):
            add(AcceptanceReferenceKind.PRODUCT_ROLE, fk.product, fk.pointer, field=fk.field)
        if fk.parent_product in scope_products and (not target_names or fk.parent_field in target_names):
            add(
                AcceptanceReferenceKind.FOREIGN_KEY_PARENT,
                fk.parent_product,
                fk.pointer,
                field=fk.parent_field,
            )

    for path_key, entries in facts.acceptance.references.items():
        if len(path_key) >= 2 and path_key[0] in scope_products:
            field_name = ".".join(path_key[1:])
            if not target_names or field_name in target_names:
                for entry in entries:
                    add(AcceptanceReferenceKind.EXPECTATION, path_key[0], entry.pointer, field=field_name)

    for row_cond in facts.acceptance.row_conditions:
        if row_cond.product not in scope_products:
            continue
        scan = scan_expression_fields(row_cond.condition)
        if scan.unresolved_reason is not None:
            unresolved.append(
                FieldImpactUnresolved(
                    file="acceptance/build.json",
                    kind="opaque_expression",
                    reason=f"{row_cond.pointer}: {scan.unresolved_reason}",
                )
            )
        if not target_names or (scan.field_names & target_names):
            add(
                AcceptanceReferenceKind.ROW_CONDITION,
                row_cond.product,
                row_cond.pointer,
                condition=row_cond.condition,
            )
    return tuple(refs), tuple(unresolved)


def _scan_python_and_unresolved(
    target_names: frozenset[str],
    facts: ModelFacts,
) -> tuple[tuple[FieldImpactPythonReference, ...], tuple[FieldImpactUnresolved, ...]]:
    python_refs: list[FieldImpactPythonReference] = []
    unresolved: list[FieldImpactUnresolved] = []

    for diag in facts.diagnostics:
        if diag.code == _UNRESOLVED_INCLUDE_CODE:
            unresolved.append(
                FieldImpactUnresolved(
                    file=diag.location.file if diag.location else "datamimic.xml",
                    line=diag.location.line if diag.location else None,
                    kind="unresolved_include",
                    reason="Non-XML or non-portable include is not expanded by static field-impact inspection.",
                )
            )

    if facts.impact_facts is None:
        return (), tuple(unresolved)

    for site in facts.impact_facts.execute_sites:
        if site.status == ExecuteScriptStatus.DYNAMIC:
            unresolved.append(
                FieldImpactUnresolved(
                    file=site.file,
                    line=site.line,
                    kind="dynamic_script_uri",
                    reason=f"Dynamic <execute uri='{site.uri}'/> cannot be resolved statically.",
                )
            )
        elif site.status == ExecuteScriptStatus.OPAQUE:
            unresolved.append(
                FieldImpactUnresolved(
                    file=site.file,
                    line=site.line,
                    kind="opaque_script",
                    reason="Inline or non-Python execution is outside static inspection.",
                )
            )
        elif site.status == ExecuteScriptStatus.NON_PORTABLE:
            unresolved.append(
                FieldImpactUnresolved(
                    file=site.file,
                    line=site.line,
                    kind="unreadable_script",
                    reason=f"Non-portable <execute uri='{site.uri}'/> is outside static inspection bounds.",
                )
            )

    for script in facts.impact_facts.python_scripts:
        if script.unreadable_reason is not None:
            unresolved.append(
                FieldImpactUnresolved(
                    file=script.uri,
                    kind="unreadable_script",
                    reason=script.unreadable_reason,
                )
            )
            continue
        hits, script_unresolved = scan_python_script_for_fields(script.source, target_names)
        for hit in hits:
            python_refs.append(
                FieldImpactPythonReference(
                    file=script.uri,
                    line=hit.line,
                    function=hit.function,
                    kind=str(hit.kind),
                    snippet=hit.snippet,
                )
            )
        for item in script_unresolved:
            unresolved.append(
                FieldImpactUnresolved(
                    file=script.uri,
                    line=item.line,
                    kind=str(item.kind),
                    reason=item.reason,
                )
            )
    return tuple(python_refs), tuple(unresolved)


def field_impact(
    facts: ModelFacts,
    product: str,
    field_path: str | None = None,
    *,
    declaration_id: str | None = None,
) -> FieldImpactResult:
    """Compute compact downstream impact across XML, memstore, Acceptance and Python helpers."""
    if not facts.scope.impact or facts.impact_facts is None:
        raise ValueError("Inspection does not cover field impact.")
    path_parts = _parse_field_path(field_path)
    if field_path is not None and path_parts is None:
        return FieldImpactResult.from_input_error(
            "field_path must contain only nonempty segments.", product, field_path
        )
    if not facts.files:
        return FieldImpactResult(
            outcome=FieldImpactOutcome.PARTIAL, product=product, field_path=field_path, diagnostics=facts.diagnostics
        )

    diagnostics = list(facts.diagnostics)
    products = [
        item
        for item in facts.select(product, declaration_id, identify=declaration_id is not None)
        if item.name == product
    ]
    if declaration_id is not None and not products:
        return FieldImpactResult.from_input_error(STALE_DECLARATION, product, field_path)
    if not products:
        diagnostics.append(OverviewDiagnostic(code="product_not_found"))
        return FieldImpactResult(
            outcome=FieldImpactOutcome.PARTIAL if facts.diagnostics else FieldImpactOutcome.NOT_FOUND,
            product=product,
            field_path=field_path,
            diagnostics=tuple(diagnostics),
        )

    declaration, field_diagnostics = _select_declaration(products, product, path_parts)
    diagnostics.extend(field_diagnostics)
    for item in products:
        diagnostics.extend(item.field_diagnostics)
    if facts.name_counts.get(product, 0) > 1:
        return FieldImpactResult(
            outcome=FieldImpactOutcome.PARTIAL,
            product=product,
            field_path=field_path,
            declaration=declaration if declaration_id is not None else None,
            unresolved=(
                FieldImpactUnresolved(
                    file=products[0].location.file,
                    line=products[0].location.line,
                    kind="ambiguous_product",
                    reason="Repeated product prevents unique impact binding resolution.",
                ),
            ),
            diagnostics=tuple(diagnostics),
        )
    if path_parts is not None and declaration is None:
        return FieldImpactResult(
            outcome=FieldImpactOutcome.PARTIAL
            if facts.diagnostics
            or any(item.field_diagnostics or item.source.kind != EndpointKind.NONE for item in products)
            or bool(field_diagnostics and field_diagnostics[0].location)
            else FieldImpactOutcome.NOT_FOUND,
            product=product,
            field_path=field_path,
            diagnostics=tuple(diagnostics),
        )

    if path_parts is not None:
        target_names = frozenset({".".join(path_parts)})
    else:
        target_names = frozenset(".".join(field.path[1:]) for item in products for field in item.fields or ())

    direct_xml, expr_unresolved = _direct_xml_refs(product, declaration, target_names, facts)
    all_unresolved: list[FieldImpactUnresolved] = list(expr_unresolved)
    if path_parts and len(path_parts) > 1:
        all_unresolved.append(
            FieldImpactUnresolved(
                file=products[0].location.file,
                line=products[0].location.line,
                kind="nested_path_scope",
                reason="Dynamic helpers and nested passthrough shape cannot be proven.",
            )
        )

    passthrough_edges = _walk_memstore_consumers(product, facts.impact_facts.memstore_edges)
    passthroughs: list[FieldImpactMemstorePassthrough] = []
    implicit_passthrough_products: set[str] = set()
    for edge, chain in passthrough_edges:
        if any(facts.name_counts.get(name, 0) != 1 for name in (*chain, edge.consumer_product)):
            all_unresolved.append(
                FieldImpactUnresolved(
                    file=edge.location.file,
                    line=edge.location.line,
                    kind="ambiguous_product",
                    reason="Memstore route contains an ambiguous or missing product declaration.",
                )
            )
            continue
        if edge.variable_name is not None:
            propagation = MemstorePropagation.VARIABLE_READ
            consumer_refs: tuple[FieldImpactXmlReference, ...] = ()
        else:
            consumer_refs, consumer_unresolved = _direct_xml_refs(edge.consumer_product, None, target_names, facts)
            all_unresolved.extend(consumer_unresolved)
            has_explicit_key = any(
                ref.element_tag in _DIRECT_FIELD_TAGS and ref.name is not None and ref.name in target_names
                for ref in consumer_refs
            )
            propagation = MemstorePropagation.EXPLICIT_KEY if has_explicit_key else MemstorePropagation.IMPLICIT_PRODUCT
            implicit_passthrough_products.add(edge.consumer_product)
        passthroughs.append(
            FieldImpactMemstorePassthrough(
                consumer_product=edge.consumer_product,
                source_product=edge.source_entity,
                via=chain,
                location=edge.location,
                propagation=propagation,
                variable_name=edge.variable_name,
                direct_references=consumer_refs,
            )
        )

    acceptance_refs, acceptance_unresolved = _collect_acceptance_references(
        product, frozenset(implicit_passthrough_products), target_names, facts
    )
    all_unresolved.extend(acceptance_unresolved)
    python_refs, python_unresolved = _scan_python_and_unresolved(target_names, facts)
    all_unresolved.extend(python_unresolved)
    deduped_unresolved = tuple(
        {(item.file, item.line, item.kind, item.reason): item for item in all_unresolved}.values()
    )
    outcome = FieldImpactOutcome.PARTIAL if deduped_unresolved or diagnostics else FieldImpactOutcome.COMPLETE

    return FieldImpactResult(
        outcome=outcome,
        product=product,
        field_path=field_path,
        declaration=declaration,
        direct_xml_references=direct_xml,
        memstore_passthroughs=tuple(passthroughs),
        acceptance_references=acceptance_refs,
        python_references=python_refs,
        unresolved=deduped_unresolved,
        diagnostics=tuple(diagnostics),
    )
