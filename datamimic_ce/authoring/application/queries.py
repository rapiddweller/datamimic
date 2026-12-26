# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read a project's declarations and check proposed changes without executing or publishing them."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from datamimic_ce.authoring.application.build import BuildPreflight
from datamimic_ce.authoring.application.candidate import validate_candidate
from datamimic_ce.authoring.application.inspection import inspect_model, inspect_relationships
from datamimic_ce.authoring.domain.candidate import CandidateFileEdit, CandidateValidationResult
from datamimic_ce.authoring.domain.field_impact import FieldImpactResult
from datamimic_ce.authoring.domain.field_lineage import FieldLineageResult
from datamimic_ce.authoring.domain.field_references import FieldPath, FieldReferencesResult
from datamimic_ce.authoring.domain.model_facts import InspectionScope, ModelFacts
from datamimic_ce.authoring.domain.model_overview import INVALID_ID_SCOPE, ModelOverviewResult
from datamimic_ce.authoring.domain.relationships import ModelRelationshipsResult
from datamimic_ce.authoring.ports import ProjectWorkspace
from datamimic_ce.authoring.projection.field_impact import field_impact
from datamimic_ce.authoring.projection.field_lineage import field_lineage
from datamimic_ce.authoring.projection.field_references import field_references
from datamimic_ce.authoring.projection.model_overview import OverviewQuery, model_overview


class ModelInspection:
    """Static project queries shared by Python, CLI and MCP."""

    def __init__(
        self, files: ProjectWorkspace, preflight: BuildPreflight, exporters: Callable[[], frozenset[str]]
    ) -> None:
        self._reader = files
        self._preflight = preflight
        self._exporters = exporters

    def _inspect(self, scope: InspectionScope) -> ModelFacts:
        return inspect_model(self._reader, self._exporters(), scope)

    def model_overview(
        self,
        product: str | None = None,
        *,
        limit: int | None = None,
        offset: int = 0,
        topology: bool = False,
        topology_product: str | None = None,
        identify: bool = False,
        client: str | None = None,
        declaration_id: str | None = None,
    ) -> ModelOverviewResult:
        """Inspect declarations without executing the project."""
        query = OverviewQuery(
            product=product,
            limit=limit,
            offset=offset,
            topology=topology,
            topology_product=topology_product,
            identify=identify,
            client=client,
            declaration_id=declaration_id,
        )

        if error := query.input_error():
            return ModelOverviewResult.from_input_error(error)
        return model_overview(self._inspect(InspectionScope(product, identify=query.with_ids)), query)

    def field_references(
        self,
        product: str,
        field_path: FieldPath,
        *,
        declaration_id: str | None = None,
        field_id: str | None = None,
    ) -> FieldReferencesResult:
        """Find explicit references to one declared field without running the project."""
        if field_id is not None and declaration_id is None:
            return FieldReferencesResult.from_input_error("field_id requires declaration_id.", product, field_path)
        if declaration_id is not None and not product:
            return FieldReferencesResult.from_input_error(INVALID_ID_SCOPE, product, field_path)
        return field_references(
            self._inspect(InspectionScope(product, identify=declaration_id is not None, references=True)),
            product,
            field_path,
            declaration_id=declaration_id,
            field_id=field_id,
        )

    def field_impact(
        self,
        product: str,
        field_path: str | None = None,
        *,
        declaration_id: str | None = None,
    ) -> FieldImpactResult:
        """Analyze downstream impact of a declared product or field across XML, memstore, Acceptance and Python."""
        if not product:
            return FieldImpactResult.from_input_error("product must be nonempty.", product, field_path)
        return field_impact(
            self._inspect(InspectionScope(product, identify=declaration_id is not None, impact=True)),
            product,
            field_path,
            declaration_id=declaration_id,
        )

    def field_lineage(self, product: str, field_path: str, *, declaration_id: str | None = None) -> FieldLineageResult:
        """Trace static value origins without running the project."""
        if not product or any(not part.strip() for part in field_path.split(".")):
            return FieldLineageResult.from_input_error("Product and field path must be nonempty.", product, field_path)
        return field_lineage(
            self._inspect(InspectionScope(product, identify=declaration_id is not None, lineage=True)),
            product,
            field_path,
            declaration_id,
        )

    def inspect_relationships(self, product: str | None = None, *, identify: bool = False) -> ModelRelationshipsResult:
        """Report how products relate (declared keys, exact parent copies, nesting) without running the project."""
        return inspect_relationships(self._reader, self._exporters(), product=product, identify=identify)

    def validate_candidate(
        self, edits: Sequence[CandidateFileEdit], *, product: str | None = None, identify: bool = False
    ) -> CandidateValidationResult:
        """Check project edits and relationships without writing files or executing the model."""
        return validate_candidate(
            self._reader, self._preflight, edits, self._exporters(), product=product, identify=identify
        )
