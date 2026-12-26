# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public result for a declaration-only project overview."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from datamimic_ce.authoring.domain.common import AuthoringModel

SOURCE_COLUMN_KIND = "column"
STALE_DECLARATION = "Declaration not found in this revision. Repeat the product lookup with identify=true."
INVALID_ID_SCOPE = "identify requires product or client, and declaration_id requires product"


class OverviewLocation(AuthoringModel):
    file: str
    line: int | None = None


class OverviewField(AuthoringModel):
    name: str
    kind: str
    path: tuple[str, ...]
    location: OverviewLocation
    field_id: str | None = Field(default=None, exclude_if=lambda value: value is None)


class OverviewCheck(AuthoringModel):
    kind: str
    status: Literal["declared"] = "declared"


class EndpointKind(StrEnum):
    NONE = "none"
    UNKNOWN = "unknown"
    DYNAMIC = "dynamic"
    FILE = "file"
    CLIENT = "client"
    EXPORTER = "exporter"


class InspectionOutcome(StrEnum):
    READY = "ready"
    PARTIAL = "partial"
    REJECTED = "rejected"


class OverviewEndpoint(AuthoringModel):
    kind: Literal[
        EndpointKind.NONE,
        EndpointKind.UNKNOWN,
        EndpointKind.DYNAMIC,
        EndpointKind.FILE,
        EndpointKind.CLIENT,
        EndpointKind.EXPORTER,
    ]
    value: str | None = None


class OverviewIncludeSite(AuthoringModel):
    """A lexical include declaration, not a claim that it executes.

    include_site_id distinguishes sites within a revision; it is not a product declaration selector.
    """

    location: OverviewLocation
    include_site_id: str = Field(description="Revision-scoped site identity; not usable as a product selector.")
    enclosing_product_id: str | None = None


class OverviewProduct(AuthoringModel):
    name: str
    source: OverviewEndpoint
    targets: tuple[OverviewEndpoint, ...] = ()
    location: OverviewLocation
    checks: tuple[OverviewCheck, ...] = ()
    fields: tuple[OverviewField, ...] | None = None
    declaration_id: str | None = Field(default=None, exclude_if=lambda value: value is None)
    lexical_parent: OverviewLocation | None = Field(default=None, exclude_if=lambda value: value is None)
    include_sites: tuple[OverviewIncludeSite, ...] | None = Field(default=None, exclude_if=lambda value: value is None)
    include_sites_omitted: int | None = Field(default=None, exclude_if=lambda value: value is None)


class OverviewDiagnostic(AuthoringModel):
    code: str
    location: OverviewLocation | None = None
    message: str | None = None


class OverviewRelationship(AuthoringModel):
    product: str
    field: str
    parent_product: str
    parent_field: str
    status: Literal["declared"] = "declared"


class OverviewLexicalNesting(AuthoringModel):
    """Static XML containment, not a relationship or runtime guarantee."""

    parent_product: str
    child_product: str
    occurrences: int
    location: OverviewLocation


class OverviewTopology(AuthoringModel):
    """Aggregate authored declarations, not runtime behavior."""

    declaration_count: int
    named_declaration_count: int
    distinct_product_count: int
    source_categories: dict[str, int]
    target_categories: dict[str, int]
    declared_links: tuple[OverviewRelationship, ...] = ()
    declared_links_omitted: int = 0
    lexical_nesting: tuple[OverviewLexicalNesting, ...] = ()
    lexical_nesting_omitted: int = 0


class ModelOverviewResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal[InspectionOutcome.READY, InspectionOutcome.PARTIAL, InspectionOutcome.REJECTED]
    entry: str = "datamimic.xml"
    files: tuple[str, ...] = ()
    products: tuple[OverviewProduct, ...] = ()
    relationships: tuple[OverviewRelationship, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()
    diagnostics_omitted: int = 0
    next_offset: int | None = None
    topology: OverviewTopology | None = Field(default=None, exclude_if=lambda value: value is None)

    @classmethod
    def from_input_error(cls, message: str) -> ModelOverviewResult:
        return cls(outcome=InspectionOutcome.REJECTED, diagnostics=(OverviewDiagnostic(code="input", message=message),))
