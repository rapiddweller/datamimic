# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read-only semantic relationship query result."""

from __future__ import annotations

from typing import Literal

from datamimic_ce.authoring.domain.common import AuthoringModel
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome, OverviewDiagnostic, OverviewLocation

RelationshipMechanism = Literal["exact_parent_copy", "declared_foreign_key", "lexical_nesting"]
KeyScope = Literal["global", "composite", "undeclared"]


class RelationshipEvidence(AuthoringModel):
    """What static inspection knows about one relationship. It never executes the project, so ``observed`` is False."""

    declared: bool
    resolved: bool
    required: bool
    observed: bool = False
    unresolved: tuple[str, ...] = ()


class SemanticRelationship(AuthoringModel):
    child_product: str
    child_field: str | None = None
    child_list_field: str | None = None
    child_declaration_id: str | None = None
    child_field_id: str | None = None
    child_location: OverviewLocation | None = None
    parent_product: str
    parent_field: str | None = None
    parent_declaration_id: str | None = None
    parent_field_id: str | None = None
    parent_location: OverviewLocation | None = None
    mechanism: RelationshipMechanism
    evidence: RelationshipEvidence
    acceptance_pointer: str | None = None
    parent_key_scope: KeyScope = "undeclared"


class ModelRelationshipsResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal[InspectionOutcome.READY, InspectionOutcome.PARTIAL, InspectionOutcome.REJECTED]
    files: tuple[str, ...] = ()
    relationships: tuple[SemanticRelationship, ...] = ()
    diagnostics: tuple[OverviewDiagnostic, ...] = ()

    @classmethod
    def from_input_error(cls, message: str) -> ModelRelationshipsResult:
        return cls(outcome=InspectionOutcome.REJECTED, diagnostics=(OverviewDiagnostic(code="input", message=message),))
