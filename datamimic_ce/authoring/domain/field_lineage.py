# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from enum import StrEnum
from typing import Literal

from datamimic_ce.authoring.domain.common import AuthoringModel
from datamimic_ce.authoring.domain.model_overview import OverviewDiagnostic, OverviewLocation


class FieldLineageOutcome(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    NOT_FOUND = "not_found"


class LineageKind(StrEnum):
    FIELD = "field"
    VARIABLE = "variable"
    EXPRESSION = "expression"
    FILE_SOURCE = "file_source"
    MEMSTORE = "memstore"
    PROPERTY_INCLUDE = "property_include"
    PYTHON_HELPER = "python_helper"


class LineageOrigin(AuthoringModel):
    kind: LineageKind
    location: OverviewLocation
    product: str | None = None
    name: str | None = None
    expression: str | None = None
    source: str | None = None


class FieldLineageResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: FieldLineageOutcome
    product: str
    field_path: str
    origins: tuple[LineageOrigin, ...] = ()
    unresolved: tuple[OverviewDiagnostic, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()

    @classmethod
    def from_input_error(cls, message: str, product: str, field_path: str) -> "FieldLineageResult":
        return cls(
            outcome=FieldLineageOutcome.NOT_FOUND,
            product=product,
            field_path=field_path,
            diagnostics=(OverviewDiagnostic(code="input", message=message),),
        )
