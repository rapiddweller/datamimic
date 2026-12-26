# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read-only field impact query models and internal static evidence records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from pydantic import Field

from datamimic_ce.authoring.domain.common import AuthoringModel
from datamimic_ce.authoring.domain.field_references import FieldPath
from datamimic_ce.authoring.domain.model_overview import OverviewDiagnostic, OverviewField, OverviewLocation


class FieldImpactOutcome(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    NOT_FOUND = "not_found"


class MemstorePropagation(StrEnum):
    IMPLICIT_PRODUCT = "implicit_product"
    EXPLICIT_KEY = "explicit_key"
    VARIABLE_READ = "variable_read"


class AcceptanceReferenceKind(StrEnum):
    PRODUCT_ROLE = "product_role"
    FOREIGN_KEY_PARENT = "foreign_key_parent"
    EXPECTATION = "expectation"
    ROW_CONDITION = "row_condition"


class FieldImpactXmlReference(AuthoringModel):
    file: str
    line: int | None = None
    product: str
    element_tag: str
    attribute: str
    name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    expression: str


class FieldImpactMemstorePassthrough(AuthoringModel):
    consumer_product: str
    source_product: str
    via: tuple[str, ...]
    location: OverviewLocation
    propagation: MemstorePropagation
    variable_name: str | None = Field(default=None, exclude_if=lambda value: value is None)
    direct_references: tuple[FieldImpactXmlReference, ...] = ()


class FieldImpactAcceptanceReference(AuthoringModel):
    kind: AcceptanceReferenceKind
    product: str
    pointer: str
    field: str | None = Field(default=None, exclude_if=lambda value: value is None)
    condition: str | None = Field(default=None, exclude_if=lambda value: value is None)
    via_passthrough: bool = False


class FieldImpactPythonReference(AuthoringModel):
    file: str
    line: int
    function: str
    kind: str
    snippet: str


class FieldImpactUnresolved(AuthoringModel):
    file: str
    line: int | None = Field(default=None, exclude_if=lambda value: value is None)
    kind: str
    reason: str


class FieldImpactResult(AuthoringModel):
    """Compact read-only impact analysis for one declared product and optional field."""

    schema_version: Literal["1"] = "1"
    outcome: FieldImpactOutcome
    product: str
    field_path: str | None = None
    declaration: OverviewField | None = None
    direct_xml_references: tuple[FieldImpactXmlReference, ...] = ()
    memstore_passthroughs: tuple[FieldImpactMemstorePassthrough, ...] = ()
    acceptance_references: tuple[FieldImpactAcceptanceReference, ...] = ()
    python_references: tuple[FieldImpactPythonReference, ...] = ()
    unresolved: tuple[FieldImpactUnresolved, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()

    @classmethod
    def from_input_error(cls, message: str, product: str, field_path: str | None = None) -> FieldImpactResult:
        return cls(
            outcome=FieldImpactOutcome.NOT_FOUND,
            product=product,
            field_path=field_path,
            diagnostics=(OverviewDiagnostic(code="input", message=message),),
        )


@dataclass(frozen=True, slots=True)
class MemstoreEdge:
    """Static read of a memstore product by a generate block or a nested variable."""

    consumer_product: str
    source_entity: str
    client_id: str
    location: OverviewLocation
    variable_name: str | None = None


@dataclass(frozen=True, slots=True)
class XmlExpressionSite:
    """One script, condition, where or count attribute attached to an XML element inside a product."""

    file: str
    line: int | None
    product: str | None
    declaration_index: int
    field_path: FieldPath | None
    element_tag: str
    name: str | None
    attribute: str
    expression: str


class ExecuteScriptStatus(StrEnum):
    PORTABLE = "portable"
    DYNAMIC = "dynamic"
    NON_PORTABLE = "non_portable"
    OPAQUE = "opaque"


@dataclass(frozen=True, slots=True)
class ExecuteScriptSite:
    """Static ``<execute uri="..."/>`` reference discovered during impact inspection."""

    file: str
    line: int | None
    uri: str
    status: ExecuteScriptStatus
    resolved_path: str | None = None


@dataclass(frozen=True, slots=True)
class PythonScriptFile:
    """Bounded UTF-8 source text of an executed Python helper read through ``ProjectReader``."""

    uri: str
    source: str
    unreadable_reason: str | None = None


@dataclass(frozen=True, slots=True)
class PropertyIncludeSite:
    uri: str
    location: OverviewLocation
    keys: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class ImpactFacts:
    """Static evidence shared by field impact and lineage."""

    memstore_edges: tuple[MemstoreEdge, ...] = ()
    xml_expressions: tuple[XmlExpressionSite, ...] = ()
    execute_sites: tuple[ExecuteScriptSite, ...] = ()
    python_scripts: tuple[PythonScriptFile, ...] = ()
    property_includes: tuple[PropertyIncludeSite, ...] = ()
