# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project explicit acceptance references without executing expressions."""

from __future__ import annotations

from datamimic_ce.authoring.domain.field_references import FieldReference, FieldReferencesResult
from datamimic_ce.authoring.domain.model_facts import ModelFacts
from datamimic_ce.authoring.domain.model_overview import (
    STALE_DECLARATION,
    EndpointKind,
    InspectionOutcome,
    OverviewDiagnostic,
    OverviewLocation,
)

_MAX_AMBIGUITY_LOCATIONS = 20


def field_references(
    facts: ModelFacts,
    product: str,
    field_path: tuple[str, ...],
    *,
    declaration_id: str | None = None,
    field_id: str | None = None,
) -> FieldReferencesResult:
    if not facts.scope.references:
        raise ValueError("Inspection does not cover field references.")
    if not facts.files:
        return FieldReferencesResult(
            outcome=InspectionOutcome.REJECTED, product=product, field_path=field_path, diagnostics=facts.diagnostics
        )
    diagnostics = list(facts.diagnostics)
    products = []
    for item in facts.select(product, declaration_id, identify=declaration_id is not None):
        if item.name is None:
            diagnostics.append(OverviewDiagnostic(code="unknown_product_name", location=item.location))
        else:
            products.append(item)
            diagnostics.extend(item.field_diagnostics)
    if declaration_id is not None and not products:
        return FieldReferencesResult.from_input_error(STALE_DECLARATION, product, field_path)
    diagnostics.extend(facts.product_diagnostics(product))
    declarations = [field for item in products for field in item.fields or () if field.path == (product, *field_path)]
    duplicate_field_path = len(declarations) > 1
    if field_id is not None:
        declarations = [field for field in declarations if field.field_id == field_id]
        if duplicate_field_path:
            diagnostics.append(
                OverviewDiagnostic(
                    code="ambiguous_acceptance_field",
                    message="Acceptance uses field paths and cannot identify one of these declarations.",
                )
            )
    if len(products) > 1 or len(declarations) > 1:
        candidates = products if len(products) > 1 else declarations
        locations = list(dict.fromkeys((item.location.file, item.location.line) for item in candidates))
        diagnostics.extend(
            OverviewDiagnostic(code="ambiguous_field", location=OverviewLocation(file=file, line=line))
            for file, line in locations[:_MAX_AMBIGUITY_LOCATIONS]
        )
        diagnostics.append(
            OverviewDiagnostic(
                code="ambiguous_field",
                message="Use model overview with product and identify=true to find declaration_id and field_id.",
            )
        )
        if len(locations) > _MAX_AMBIGUITY_LOCATIONS:
            diagnostics.append(
                OverviewDiagnostic(code="ambiguous_field", message=f"{len(locations)} candidate locations in total.")
            )
    elif not declarations:
        diagnostics.append(OverviewDiagnostic(code="field_not_found"))
        diagnostics.extend(
            OverviewDiagnostic(code="unresolved_source_fields", location=item.location)
            for item in products
            if item.source.kind != EndpointKind.NONE
        )
    if not field_path:
        diagnostics.append(OverviewDiagnostic(code="invalid_field_path"))
    if len(products) != 1 or len(declarations) != 1 or not field_path:
        return FieldReferencesResult(
            outcome=InspectionOutcome.REJECTED, product=product, field_path=field_path, diagnostics=tuple(diagnostics)
        )

    acceptance = facts.acceptance
    references: tuple[FieldReference, ...] = ()
    if not duplicate_field_path and facts.name_counts[product] == 1:
        references = acceptance.references.get((product, *field_path), ())
        diagnostics.extend(acceptance.reference_diagnostics)
    if len(field_path) == 1 and not duplicate_field_path:
        # XML copies bind to the selected declaration itself, independent of Acceptance's name-based uniqueness.
        references += tuple(
            FieldReference(
                kind="parent_field_reference",
                location=usage.location,
                pointer=f"{usage.child_product}.{usage.child_field}",
            )
            for usage in facts.parent_usages
            if usage.parent_declaration_index == products[0].declaration_index and usage.parent_field == field_path[0]
        )
    opaque_locations = facts.opaque_locations
    if declaration_id is not None and opaque_locations:
        selected_file = declarations[0].location.file
        example = next((location for location in opaque_locations if location.file == selected_file), None)
        diagnostics.append(
            OverviewDiagnostic(
                code="opaque_expression",
                location=example,
                message=f"{len(opaque_locations)} inspected descriptors contain expressions that may hide references.",
            )
        )
    else:
        diagnostics.extend(
            OverviewDiagnostic(code="opaque_expression", location=location) for location in opaque_locations
        )
    return FieldReferencesResult(
        outcome=InspectionOutcome.PARTIAL if diagnostics else InspectionOutcome.READY,
        product=product,
        field_path=field_path,
        declaration=declarations[0],
        references=references,
        diagnostics=tuple(diagnostics),
    )
