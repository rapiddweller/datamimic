# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Correlate declared foreign keys, exact parent copies and lexical nesting without executing anything."""

from __future__ import annotations

from datamimic_ce.authoring.domain.model_facts import (
    Declaration,
    DeclaredForeignKey,
    DeclaredIdentifier,
    ModelFacts,
    ParentFieldUsage,
)
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome, OverviewDiagnostic, OverviewField
from datamimic_ce.authoring.domain.relationships import (
    KeyScope,
    ModelRelationshipsResult,
    RelationshipEvidence,
    RelationshipMechanism,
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


def _fields(declaration: Declaration, path: tuple[str, ...]) -> list[OverviewField]:
    return [item for item in declaration.fields or () if item.path == path]


def _same_pair(role: DeclaredForeignKey, usage: ParentFieldUsage) -> bool:
    return role.list_field is None and (role.product, role.field, role.parent_product, role.parent_field) == (
        usage.child_product,
        usage.child_field,
        usage.parent_product,
        usage.parent_field,
    )


def model_relationships(
    facts: ModelFacts, *, product: str | None = None, identify: bool = False
) -> ModelRelationshipsResult:
    if not facts.scope.relationships or (identify and not facts.scope.identify):
        raise ValueError("Inspection does not cover relationships.")
    if not facts.files:
        return ModelRelationshipsResult(outcome=InspectionOutcome.REJECTED, diagnostics=facts.diagnostics)

    diagnostics = list(facts.diagnostics)
    declarations: dict[str, list[Declaration]] = {}
    for item in facts.declarations:
        if item.name is None:
            diagnostics.append(OverviewDiagnostic(code="unknown_product_name", location=item.location))
        else:
            declarations.setdefault(item.name, []).append(item)
    for item_list in declarations.values():
        for item in item_list:
            diagnostics.extend(item.field_diagnostics)

    def unique(name: str) -> Declaration | None:
        found = declarations.get(name, ())
        return found[0] if len(found) == 1 else None

    def ambiguity(name: str, side: str) -> list[str]:
        count = len(declarations.get(name, ()))
        return [f"missing_{side}_product"] if count == 0 else [f"ambiguous_{side}_product"] if count > 1 else []

    def ids(value: str | None) -> str | None:
        return value if identify else None

    def build(
        *,
        mechanism: RelationshipMechanism,
        child_product: str,
        child_field: str | None,
        child_list_field: str | None,
        parent_product: str,
        parent_field: str | None,
        unresolved: list[str],
        declared_pointer: str | None,
        required: bool,
        child_decl: Declaration | None,
        parent_decl: Declaration | None,
        usage: ParentFieldUsage | None,
    ) -> SemanticRelationship:
        child_path = (child_product, *filter(None, (child_list_field, child_field)))
        child_matches = _fields(child_decl, child_path) if child_decl is not None and child_field else []
        parent_matches = (
            _fields(parent_decl, (parent_product, parent_field)) if parent_decl is not None and parent_field else []
        )
        # Several same-named fields cannot be told apart by name, so never pick one of them.
        child_declared = child_matches[0] if len(child_matches) == 1 else None
        parent_declared = parent_matches[0] if len(parent_matches) == 1 else None
        for side, decl, field_name, found in (
            ("child", child_decl, child_field, child_matches),
            ("parent", parent_decl, parent_field, parent_matches),
        ):
            if decl is not None and field_name and len(found) != 1:
                unresolved.append(f"{'missing' if not found else 'ambiguous'}_{side}_field")
        if usage is not None and usage.transforms_value:
            unresolved.append("transformed_parent_copy")
        # An opaque expression in the child's file may hide the missing copy, so name that gap too.
        if (
            unresolved
            and child_decl is not None
            and any(location.file == child_decl.location.file for location in facts.opaque_locations)
        ):
            unresolved.append("opaque_expression")
        child_location = (
            child_declared.location
            if child_declared
            else child_decl.location
            if child_decl is not None and len(child_matches) > 1
            else usage.location
            if usage
            else child_decl.location
            if child_decl
            else None
        )
        parent_location = parent_declared.location if parent_declared else parent_decl.location if parent_decl else None
        return SemanticRelationship(
            child_product=child_product,
            child_field=child_field,
            child_list_field=child_list_field,
            child_declaration_id=ids(
                usage.child_declaration_id if usage else child_decl.declaration_id if child_decl else None
            ),
            child_field_id=ids(child_declared.field_id if child_declared else None),
            child_location=child_location,
            parent_product=parent_product,
            parent_field=parent_field,
            parent_declaration_id=ids(
                usage.parent_declaration_id if usage else parent_decl.declaration_id if parent_decl else None
            ),
            parent_field_id=ids(parent_declared.field_id if parent_declared else None),
            parent_location=parent_location,
            mechanism=mechanism,
            evidence=RelationshipEvidence(
                declared=True, resolved=not unresolved, required=required, unresolved=tuple(dict.fromkeys(unresolved))
            ),
            acceptance_pointer=declared_pointer,
            parent_key_scope=_key_scope(facts, parent_product, parent_field),
        )

    relationships: list[SemanticRelationship] = []
    matched: set[ParentFieldUsage] = set()
    covered: set[tuple[int, int | None]] = set()

    for role in facts.acceptance.foreign_keys:
        covered.update(
            (item.declaration_index, item.parent_declaration_index)
            for item in facts.declarations
            if item.name == role.product and item.parent_name == role.parent_product
        )
        matching = [item for item in facts.parent_usages if _same_pair(role, item)]
        unresolved = [*ambiguity(role.product, "child"), *ambiguity(role.parent_product, "parent")]
        child_decl = unique(role.product)
        parent_decl = unique(role.parent_product)
        usage: ParentFieldUsage | None = None
        if len(matching) == 1 and child_decl is not None and parent_decl is not None:
            usage = matching[0]
            matched.add(usage)
        elif len(matching) > 1:
            unresolved.append("ambiguous_parent_copy")
        elif (
            not matching
            and role.list_field is None
            and any(item.parent_name == role.parent_product for item in declarations.get(role.product, ()))
        ):
            unresolved.append("missing_exact_parent_copy")
        relationships.append(
            build(
                mechanism="exact_parent_copy" if usage is not None else "declared_foreign_key",
                child_product=role.product,
                child_field=role.field,
                child_list_field=role.list_field,
                parent_product=role.parent_product,
                parent_field=role.parent_field,
                unresolved=unresolved,
                declared_pointer=role.pointer,
                required=True,
                child_decl=child_decl,
                parent_decl=parent_decl,
                usage=usage,
            )
        )

    for usage in facts.parent_usages:
        covered.add((usage.child_declaration_index, usage.parent_declaration_index))
        if usage in matched:
            continue
        relationships.append(
            build(
                mechanism="exact_parent_copy",
                child_product=usage.child_product,
                child_field=usage.child_field,
                child_list_field=None,
                parent_product=usage.parent_product,
                parent_field=usage.parent_field,
                unresolved=[*ambiguity(usage.child_product, "child"), *ambiguity(usage.parent_product, "parent")],
                declared_pointer=None,
                required=False,
                child_decl=facts.declarations[usage.child_declaration_index],
                parent_decl=(
                    facts.declarations[usage.parent_declaration_index]
                    if usage.parent_declaration_index is not None
                    else None
                ),
                usage=usage,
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
                child_declaration_id=ids(item.declaration_id),
                child_location=item.location,
                parent_product=item.parent_name,
                parent_declaration_id=ids(item.parent_declaration_id),
                parent_location=item.parent_location,
                mechanism="lexical_nesting",
                evidence=RelationshipEvidence(
                    declared=True,
                    resolved=False,
                    required=False,
                    unresolved=(
                        *ambiguity(item.name, "child"),
                        *ambiguity(item.parent_name, "parent"),
                        "lexical_nesting_only",
                    ),
                ),
            )
        )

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
