# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Public result for a declaration-only project overview."""

from __future__ import annotations

from typing import Literal

from datamimic_ce.authoring.domain.common import AuthoringModel


class OverviewLocation(AuthoringModel):
    file: str
    line: int | None = None


class OverviewField(AuthoringModel):
    name: str
    kind: str
    path: tuple[str, ...]
    location: OverviewLocation


class OverviewCheck(AuthoringModel):
    kind: str
    status: Literal["declared"] = "declared"


class OverviewEndpoint(AuthoringModel):
    kind: Literal["none", "unknown", "dynamic", "file", "client", "exporter"]
    value: str | None = None


class OverviewProduct(AuthoringModel):
    name: str
    source: OverviewEndpoint
    targets: tuple[OverviewEndpoint, ...] = ()
    location: OverviewLocation
    checks: tuple[OverviewCheck, ...] = ()
    fields: tuple[OverviewField, ...] | None = None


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


class ModelOverviewResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal["ready", "partial", "rejected"]
    entry: str = "datamimic.xml"
    files: tuple[str, ...] = ()
    products: tuple[OverviewProduct, ...] = ()
    relationships: tuple[OverviewRelationship, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()
    diagnostics_omitted: int = 0
    next_offset: int | None = None

    @classmethod
    def from_input_error(cls, message: str) -> ModelOverviewResult:
        return cls(outcome="rejected", diagnostics=(OverviewDiagnostic(code="input", message=message),))
