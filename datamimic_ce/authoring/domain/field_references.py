# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read-only field reference query result."""

from __future__ import annotations

from typing import Literal, TypeAlias

from datamimic_ce.authoring.domain.common import AuthoringModel
from datamimic_ce.authoring.domain.model_overview import (
    InspectionOutcome,
    OverviewDiagnostic,
    OverviewField,
    OverviewLocation,
)

FieldPath: TypeAlias = tuple[str, ...]
ReferenceKind = Literal["product_role", "foreign_key_parent", "expectation", "parent_field_reference"]


class FieldReference(AuthoringModel):
    kind: ReferenceKind
    location: OverviewLocation
    pointer: str


class FieldReferencesResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal[InspectionOutcome.READY, InspectionOutcome.PARTIAL, InspectionOutcome.REJECTED]
    product: str
    field_path: FieldPath
    declaration: OverviewField | None = None
    references: tuple[FieldReference, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()

    @classmethod
    def from_input_error(cls, message: str, product: str, field_path: FieldPath) -> FieldReferencesResult:
        return cls(
            outcome=InspectionOutcome.REJECTED,
            product=product,
            field_path=field_path,
            diagnostics=(OverviewDiagnostic(code="input", message=message),),
        )
