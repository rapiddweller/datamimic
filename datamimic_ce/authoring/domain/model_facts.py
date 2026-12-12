# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Internal declaration evidence shared by read-only queries."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from datamimic_ce.engine.dsl.api import is_property_reference

from .field_references import FieldReference
from .model_overview import (
    OverviewCheck,
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLocation,
    OverviewRelationship,
)


def declared_name(value: str | None) -> str | None:
    return value if value and not is_property_reference(value) else None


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

    @property
    def unresolved(self) -> bool:
        return any(endpoint.kind in {"dynamic", "unknown"} for endpoint in (self.source, *self.targets))


@dataclass(frozen=True, slots=True)
class AcceptanceFacts:
    checks: Mapping[str, tuple[OverviewCheck, ...]]
    relationships: tuple[OverviewRelationship, ...]
    references: Mapping[tuple[str, ...], tuple[FieldReference, ...]]
    diagnostics: tuple[OverviewDiagnostic, ...]
    reference_diagnostics: tuple[OverviewDiagnostic, ...]


@dataclass(frozen=True, slots=True)
class InspectionScope:
    """Summary by default. Detailed inspection can also collect reference evidence."""

    product: str | None = None
    identify: bool = False
    references: bool = False


@dataclass(frozen=True, slots=True)
class ModelFacts:
    """One bounded inspection. Field detail is collected only for the requested product."""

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
