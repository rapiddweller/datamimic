# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Correlate declared foreign keys, exact parent copies and lexical nesting without executing anything."""

from __future__ import annotations

from typing import Literal

from datamimic_ce.authoring.domain.model_facts import (
    Declaration,
    DeclaredForeignKey,
    DeclaredIdentifier,
    ModelFacts,
    ParentFieldUsage,
)
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome, OverviewDiagnostic, OverviewLocation
from datamimic_ce.authoring.domain.relationships import (
    KeyScope,
    ModelRelationshipsResult,
    RelationshipEvidence,
    SemanticRelationship,
)


def _key_scope(facts: ModelFacts, product: str, field: str | None) -> KeyScope:
    identifier: DeclaredIdentifier | None = next(
        (
            item
            for item in facts.acceptance.identifiers
            if item.product == product
            and item.list_field is None
            and field is not None
            and (field == item.field or field in item.additional_fields)
        ),
        None,
    )
    if identifier is None:
        return "undeclared"
    return "composite" if identifier.additional_fields else "global"


def _same_pair(role: DeclaredForeignKey, usage: ParentFieldUsage) -> bool:
    return role.list_field is None and (role.product, role.field, role.parent_product, role.parent_field) == (
        usage.child_product,
        usage.child_field,
        usage.parent_product,
        usage.parent_field,
    )


_Declarations = dict[str, list[Declaration]]


def _product_gaps(declarations: _Declarations, child: str, parent: str) -> list[str]:
    gaps = []
    for side, name in (("child", child), ("parent", parent)):
        count = len(declarations.get(name, ()))
        if count == 0:
            gaps.append(f"missing_{side}_product")
        elif count > 1:
            gaps.append(f"ambiguous_{side}_product")
    return gaps


def _resolve_field(
    declaration: Declaration | None,
    path: tuple[str, ...],
    side: Literal["child", "parent"],
    gaps: list[str],
    fallback: OverviewLocation | None = None,
) -> tuple[str | None, OverviewLocation | None]:
    if declaration is None:
        return None, fallback
    matches = [item for item in declaration.fields or () if item.path == path]
    if len(matches) == 1:
        return matches[0].field_id, matches[0].location
    if matches:
        # A usage cannot disambiguate several fields with the same name.
        gaps.append(f"ambiguous_{side}_field")
        return None, declaration.location
    gaps.append(f"missing_{side}_field")
    return None, fallback or declaration.location


def _relationship_evidence(
    facts: ModelFacts, child: Declaration | None, usage: ParentFieldUsage | None, gaps: list[str], *, required: bool
) -> RelationshipEvidence:
    if usage is not None and usage.transforms_value:
        gaps.append("transformed_parent_copy")
    # An opaque expression in the child's file may hide the missing copy.
    if gaps and child is not None and any(location.file == child.location.file for location in facts.opaque_locations):
        gaps.append("opaque_expression")
    return RelationshipEvidence(
        declared=True, resolved=not gaps, required=required, unresolved=tuple(dict.fromkeys(gaps))
    )


def _field_relationship(
    facts: ModelFacts,
    source: DeclaredForeignKey | ParentFieldUsage,
    child: Declaration | None,
    parent: Declaration | None,
    gaps: list[str],
    *,
    identify: bool,
    usage: ParentFieldUsage | None = None,
) -> SemanticRelationship:
    if isinstance(source, DeclaredForeignKey):
        child_product, child_field = source.product, source.field
        list_field, pointer = source.list_field, source.pointer
    else:
        child_product, child_field = source.child_product, source.child_field
        list_field, pointer = None, None
        usage = source
    child_path = (child_product, *filter(None, (list_field, child_field)))
    child_field_id, child_location = _resolve_field(child, child_path, "child", gaps, usage.location if usage else None)
    parent_field_id, parent_location = _resolve_field(
        parent, (source.parent_product, source.parent_field), "parent", gaps
    )
    if usage is not None:
        child_id, parent_id = usage.child_declaration_id, usage.parent_declaration_id
    else:
        child_id = child.declaration_id if child else None
        parent_id = parent.declaration_id if parent else None
    return SemanticRelationship(
        child_product=child_product,
        child_field=child_field,
        child_list_field=list_field,
        child_declaration_id=child_id if identify else None,
        child_field_id=child_field_id if identify else None,
        child_location=child_location,
        parent_product=source.parent_product,
        parent_field=source.parent_field,
        parent_declaration_id=parent_id if identify else None,
        parent_field_id=parent_field_id if identify else None,
        parent_location=parent_location,
        mechanism="exact_parent_copy" if usage else "declared_foreign_key",
        evidence=_relationship_evidence(facts, child, usage, gaps, required=isinstance(source, DeclaredForeignKey)),
        acceptance_pointer=pointer,
        parent_key_scope=_key_scope(facts, source.parent_product, source.parent_field),
    )


def _declared_relationship(
    facts: ModelFacts,
    declarations: _Declarations,
    role: DeclaredForeignKey,
    matched: set[ParentFieldUsage],
    *,
    identify: bool,
) -> SemanticRelationship:
    children = declarations.get(role.product, ())
    parents = declarations.get(role.parent_product, ())
    child = children[0] if len(children) == 1 else None
    parent = parents[0] if len(parents) == 1 else None
    gaps = _product_gaps(declarations, role.product, role.parent_product)
    matching = [item for item in facts.parent_usages if _same_pair(role, item)]
    usage = None
    if len(matching) == 1 and child is not None and parent is not None:
        usage = matching[0]
        matched.add(usage)
    elif len(matching) > 1:
        gaps.append("ambiguous_parent_copy")
    elif not matching and role.list_field is None and any(item.parent_name == role.parent_product for item in children):
        gaps.append("missing_exact_parent_copy")
    return _field_relationship(facts, role, child, parent, gaps, identify=identify, usage=usage)


def _relationships(facts: ModelFacts, declarations: _Declarations, *, identify: bool) -> list[SemanticRelationship]:
    relationships: list[SemanticRelationship] = []
    matched: set[ParentFieldUsage] = set()
    covered: set[tuple[int, int | None]] = set()
    for role in facts.acceptance.foreign_keys:
        covered.update(
            (item.declaration_index, item.parent_declaration_index)
            for item in declarations.get(role.product, ())
            if item.parent_name == role.parent_product
        )
        relationships.append(_declared_relationship(facts, declarations, role, matched, identify=identify))
    for usage in facts.parent_usages:
        covered.add((usage.child_declaration_index, usage.parent_declaration_index))
        if usage in matched:
            continue
        parent_index = usage.parent_declaration_index
        relationships.append(
            _field_relationship(
                facts,
                usage,
                facts.declarations[usage.child_declaration_index],
                facts.declarations[parent_index] if parent_index is not None else None,
                _product_gaps(declarations, usage.child_product, usage.parent_product),
                identify=identify,
            )
        )

    for item in facts.declarations:
        if (
            item.name is None
            or item.parent_name is None
            or (item.declaration_index, item.parent_declaration_index) in covered
        ):
            continue
        relationships.append(
            SemanticRelationship(
                child_product=item.name,
                child_declaration_id=item.declaration_id if identify else None,
                child_location=item.location,
                parent_product=item.parent_name,
                parent_declaration_id=item.parent_declaration_id if identify else None,
                parent_location=item.parent_location,
                mechanism="lexical_nesting",
                evidence=RelationshipEvidence(
                    declared=True,
                    resolved=False,
                    required=False,
                    unresolved=(
                        *_product_gaps(declarations, item.name, item.parent_name),
                        "lexical_nesting_only",
                    ),
                ),
            )
        )

    return relationships


def model_relationships(
    facts: ModelFacts, *, product: str | None = None, identify: bool = False
) -> ModelRelationshipsResult:
    if not facts.scope.relationships or (identify and not facts.scope.identify):
        raise ValueError("Inspection does not cover relationships.")
    if not facts.files:
        return ModelRelationshipsResult(outcome=InspectionOutcome.REJECTED, diagnostics=facts.diagnostics)

    diagnostics = list(facts.diagnostics)
    declarations: _Declarations = {}
    for item in facts.declarations:
        if item.name is None:
            diagnostics.append(OverviewDiagnostic(code="unknown_product_name", location=item.location))
        else:
            declarations.setdefault(item.name, []).append(item)
    diagnostics.extend(gap for group in declarations.values() for item in group for gap in item.field_diagnostics)

    relationships = _relationships(facts, declarations, identify=identify)
    if product is not None:
        if product not in facts.name_counts:
            diagnostics.append(OverviewDiagnostic(code="product_not_found"))
        relationships = [item for item in relationships if product in (item.child_product, item.parent_product)]
    diagnostics.extend(
        OverviewDiagnostic(code="opaque_expression", location=location) for location in facts.opaque_locations
    )
    return ModelRelationshipsResult(
        outcome=InspectionOutcome.PARTIAL
        if diagnostics or any(item.evidence.unresolved for item in relationships)
        else InspectionOutcome.READY,
        files=facts.files,
        relationships=tuple(relationships),
        diagnostics=tuple(diagnostics),
    )
