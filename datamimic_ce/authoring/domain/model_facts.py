# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Internal declaration evidence shared by read-only queries."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from datamimic_ce.engine.dsl.api import property_reference_path

from .field_impact import ImpactFacts
from .field_references import FieldPath, FieldReference
from .model_overview import (
    EndpointKind,
    OverviewCheck,
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLocation,
    OverviewRelationship,
)


def declared_name(value: str | None) -> str | None:
    return value if value and not property_reference_path(value) else None


@dataclass(frozen=True, slots=True)
class Declaration:
    # Unnamed declarations still count in topology. Do not invent a product name.
    name: str | None
    location: OverviewLocation
    source: OverviewEndpoint
    targets: tuple[OverviewEndpoint, ...]
    dynamic_count: bool
    parent_name: str | None
    parent_location: OverviewLocation | None
    declaration_id: str | None
    fields: tuple[OverviewField, ...] | None
    field_diagnostics: tuple[OverviewDiagnostic, ...]
    # Position in ModelFacts.declarations, and that of the enclosing declaration. Never derived from line numbers.
    declaration_index: int
    parent_declaration_index: int | None = None
    parent_declaration_id: str | None = None

    def fields_at(self, path: FieldPath) -> tuple[OverviewField, ...]:
        """Keep all matching declarations so a consumer cannot silently choose the first."""
        return tuple(field for field in self.fields or () if field.path == path)

    @property
    def unresolved(self) -> bool:
        return any(
            endpoint.kind in {EndpointKind.DYNAMIC, EndpointKind.UNKNOWN} for endpoint in (self.source, *self.targets)
        )


@dataclass(frozen=True, slots=True)
class ParentFieldUsage:
    """A nested ``<key>``/``<id>`` whose script is exactly ``parent.<field>``."""

    child_product: str
    child_field: str
    child_declaration_id: str | None
    child_field_id: str | None
    parent_product: str
    parent_field: str
    parent_declaration_id: str | None
    location: OverviewLocation
    child_declaration_index: int
    parent_declaration_index: int | None
    # True when the same node also converts or conditions the value, so it is not an unchanged copy.
    transforms_value: bool = False


@dataclass(frozen=True, slots=True)
class DeclaredForeignKey:
    product: str
    field: str
    list_field: str | None
    parent_product: str
    parent_field: str
    pointer: str


@dataclass(frozen=True, slots=True)
class DeclaredIdentifier:
    product: str
    field: str
    list_field: str | None
    additional_fields: tuple[str, ...]
    pointer: str


@dataclass(frozen=True, slots=True)
class RowConditionFact:
    product: str
    condition: str
    pointer: str


@dataclass(frozen=True, slots=True)
class AcceptanceFacts:
    checks: Mapping[str, tuple[OverviewCheck, ...]]
    references: Mapping[tuple[str, ...], tuple[FieldReference, ...]]
    diagnostics: tuple[OverviewDiagnostic, ...]
    reference_diagnostics: tuple[OverviewDiagnostic, ...]
    foreign_keys: tuple[DeclaredForeignKey, ...] = ()
    identifiers: tuple[DeclaredIdentifier, ...] = ()
    row_conditions: tuple[RowConditionFact, ...] = ()

    @property
    def relationships(self) -> tuple[OverviewRelationship, ...]:
        return tuple(
            OverviewRelationship(
                product=item.product,
                field=item.field,
                parent_product=item.parent_product,
                parent_field=item.parent_field,
            )
            for item in self.foreign_keys
            if all(declared_name(value) for value in (item.product, item.field, item.parent_product, item.parent_field))
        )


@dataclass(frozen=True, slots=True)
class InspectionScope:
    """Summary by default. Detailed inspection can also collect reference or impact evidence."""

    product: str | None = None
    identify: bool = False
    references: bool = False
    relationships: bool = False
    impact: bool = False
    lineage: bool = False

    @property
    def collect_expressions(self) -> bool:
        return self.impact or self.lineage


@dataclass(frozen=True, slots=True)
class ModelFacts:
    """One bounded inspection. Relationships and lineage also need upstream fields."""

    files: tuple[str, ...]
    clients: frozenset[str]
    declarations: tuple[Declaration, ...]
    name_counts: Mapping[str, int]
    diagnostics: tuple[OverviewDiagnostic, ...]
    acceptance: AcceptanceFacts
    opaque_locations: tuple[OverviewLocation, ...]
    include_sites: Mapping[str, tuple[OverviewIncludeSite, ...]]
    include_site_counts: Mapping[str, int]
    scope: InspectionScope
    parent_usages: tuple[ParentFieldUsage, ...] = ()
    impact_facts: ImpactFacts | None = None

    def select(self, product: str | None, declaration_id: str | None, *, identify: bool) -> Iterator[Declaration]:
        """Retain unnamed declarations as gaps. Never reuse incomplete detail for a new focus."""
        if (product is not None or identify) and (product, identify) != (self.scope.product, self.scope.identify):
            raise ValueError("Inspection does not cover the requested detail.")
        for item in self.declarations:
            if item.name is None or (
                (product is None or item.name == product)
                and (declaration_id is None or item.declaration_id == declaration_id)
            ):
                yield item

    def product_diagnostics(self, product: str) -> tuple[OverviewDiagnostic, ...]:
        """Resolve both ends against the full inventory, even for an ID selection."""
        if self.scope.identify and self.name_counts.get(product, 0) > 1:
            return (
                OverviewDiagnostic(
                    code="ambiguous_acceptance_product",
                    message="Acceptance uses product names and cannot identify one of these declarations.",
                ),
            )
        opposite_counts = {
            self.name_counts.get(edge.parent_product if edge.product == product else edge.product, 0)
            for edge in self.acceptance.relationships
            if product in (edge.product, edge.parent_product)
        }
        diagnostics: list[OverviewDiagnostic] = []
        if 0 in opposite_counts:
            diagnostics.append(
                OverviewDiagnostic(
                    code="missing_acceptance_endpoint",
                    message="An incident acceptance role names a product missing from the inspected declarations.",
                )
            )
        if any(count > 1 for count in opposite_counts):
            diagnostics.append(
                OverviewDiagnostic(
                    code="ambiguous_acceptance_endpoint",
                    message="An incident acceptance role names more than one declaration at its other endpoint.",
                )
            )
        return tuple(diagnostics)
