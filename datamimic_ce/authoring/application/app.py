# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Thin facade over independently testable authoring use cases."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import PurePosixPath

from pydantic import JsonValue

from datamimic_ce.authoring.application.build import BuildDocumentWorkflow
from datamimic_ce.authoring.application.candidate import apply_candidate, validate_candidate
from datamimic_ce.authoring.application.descriptors import DescriptorWorkflow
from datamimic_ce.authoring.application.inspection import inspect_model
from datamimic_ce.authoring.application.project_run import ProjectRunWorkflow, read_run_output
from datamimic_ce.authoring.application.raw_xml import RawXmlUseCase
from datamimic_ce.authoring.application.schema import contract_schema
from datamimic_ce.authoring.application.use_cases import (
    CompileDocumentUseCase,
    DecompileDocumentUseCase,
    runtime_version,
)
from datamimic_ce.authoring.domain.candidate import CandidateApplyResult, CandidateFileEdit, CandidateValidationResult
from datamimic_ce.authoring.domain.capabilities import (
    CapabilityDomain,
    CapabilityLookupResult,
    DslCatalogSnapshot,
    RuntimeVersion,
)
from datamimic_ce.authoring.domain.field_references import FieldReferencesResult
from datamimic_ce.authoring.domain.model_facts import InspectionScope, ModelFacts
from datamimic_ce.authoring.domain.model_overview import INVALID_ID_SCOPE, ModelOverviewResult
from datamimic_ce.authoring.domain.project_run import (
    ProjectRunRequest,
    ProjectRunResult,
    UnverifiedProjectRunResult,
)
from datamimic_ce.authoring.domain.project_scaffold import ProjectPattern, ProjectScaffold
from datamimic_ce.authoring.domain.reference import (
    AuthoringAssemblyReference,
    ReferenceLookupResult,
    ReferenceResult,
)
from datamimic_ce.authoring.domain.relationships import ModelRelationshipsResult
from datamimic_ce.authoring.domain.requests import (
    BUILD_PROTOCOL,
    AuthoringSchemaId,
    BuildResult,
    CompileDocumentRequest,
    CompileDocumentResult,
    DecompileDocumentRequest,
    DecompileDocumentResult,
    DescriptorEditRequest,
    DescriptorEditResult,
    DescriptorExcerpt,
    LintRequest,
    LintResult,
    ProjectOutputExcerpt,
    ReferenceRequest,
    ReferenceTopic,
    RunPhase,
    RunRequest,
    RunResult,
)
from datamimic_ce.authoring.ports import (
    BoundedExecutionPolicy,
    BoundedExecutor,
    DescriptorValidator,
    DmJsonDescriptorContract,
    DslCatalog,
    ExternalEffectsDetector,
    ProjectFiles,
    ProjectRunner,
)
from datamimic_ce.authoring.projection.field_references import field_references
from datamimic_ce.authoring.projection.model_overview import OverviewQuery, model_overview
from datamimic_ce.authoring.projection.relationships import model_relationships


class AuthoringApplication:
    """Expose the canonical public use-case methods without owning their rules."""

    def __init__(
        self,
        catalog: DslCatalog,
        validator: DescriptorValidator,
        executor: BoundedExecutor,
        descriptor_contract: DmJsonDescriptorContract,
        bounded_execution_policy: BoundedExecutionPolicy,
        files: ProjectFiles,
        descriptor_path: PurePosixPath,
        project_validator: DescriptorValidator,
        project_executor: BoundedExecutor,
        external_effects: ExternalEffectsDetector,
        project_runner: ProjectRunner,
    ) -> None:
        self._files = files
        self._descriptors = DescriptorWorkflow(files, descriptor_path, validator)
        self._raw_xml = RawXmlUseCase(validator, executor)
        self._catalog = catalog
        self._descriptor_contract = descriptor_contract
        self._compile_document = CompileDocumentUseCase(descriptor_contract, validator)
        self._decompile_document = DecompileDocumentUseCase(descriptor_contract, validator)
        # Build proves the project entry, so its validator and executor are bound to it, not to the descriptor.
        self._build = BuildDocumentWorkflow(
            descriptor_contract, project_validator, project_executor, bounded_execution_policy, files
        )
        self._project_run = ProjectRunWorkflow(self._build.execute, external_effects, project_runner)

    def run_project(self, request: ProjectRunRequest) -> ProjectRunResult:
        """Build the bound project, then run it for its real output within the allowed effects."""
        return self._project_run.execute(request)

    def run_project_unverified(
        self, request: ProjectRunRequest, confirm_unverified: bool
    ) -> UnverifiedProjectRunResult:
        return self._project_run.execute_unverified(request, confirm_unverified)

    def build_protocol(self) -> str:
        """The Build contract version this package speaks; clients check it instead of the package version."""
        return BUILD_PROTOCOL

    def version(self) -> RuntimeVersion:
        """The package and Python versions, the Build protocol and the source commit, shared with artifacts."""
        return runtime_version()

    def reference(self, request: ReferenceRequest) -> ReferenceLookupResult:
        return self._catalog.reference(request)

    def reference_names(self, topic: ReferenceTopic) -> tuple[str, ...]:
        """Every name addressable via ``reference(topic, name)`` for the topic."""
        result = self.reference(ReferenceRequest(topic=topic))
        if not isinstance(result, ReferenceResult):
            raise LookupError(f"the catalog has no {topic} topic listing")
        if result.rules is not None:
            return tuple(str(rule.rule_id) for rule in result.rules)
        return tuple(entry.name for entry in result.entries or ())

    def scaffold(self, pattern: ProjectPattern) -> ProjectScaffold:
        """The starter project of one pattern: the files that Build proves as written."""
        match pattern:
            case ProjectPattern.FLAT:
                name = "starter"
        result = self._catalog.reference(ReferenceRequest(topic=ReferenceTopic.ASSEMBLY, name=name))
        for entry in (result.entries or ()) if isinstance(result, ReferenceResult) else ():
            if isinstance(entry, AuthoringAssemblyReference) and entry.starter is not None:
                return ProjectScaffold.from_starter(pattern, entry.starter.entry_xml, entry.starter.acceptance)
        raise LookupError(f"the catalog has no {name} starter project")

    def capabilities(self) -> DslCatalogSnapshot:
        """Return the typed, model-derived catalog for the CLI presentation boundary."""
        return self._catalog.snapshot()

    def capability_names(self, domain: CapabilityDomain) -> tuple[str, ...]:
        """Return the names owned by one typed capability domain."""
        return self._catalog.snapshot().capability_names(domain)

    def capability(self, domain: CapabilityDomain, name: str) -> CapabilityLookupResult:
        """Return one closed lookup result from the single live catalog snapshot."""
        return self._catalog.snapshot().capability(domain, name)

    def document_schema(self) -> dict[str, JsonValue]:
        """Return the closed registry-derived DM JSON schema through the injected contract."""
        return self.schema(AuthoringSchemaId.DM_JSON_DOCUMENT_V1)

    def schema(self, schema_id: AuthoringSchemaId) -> dict[str, JsonValue]:
        """Return one enum-addressed schema from the shared generated schema owner."""
        return contract_schema(self._descriptor_contract, schema_id)

    def compile_document(self, request: CompileDocumentRequest) -> CompileDocumentResult:
        return self._compile_document.execute(request)

    def decompile_document(self, request: DecompileDocumentRequest) -> DecompileDocumentResult:
        return self._decompile_document.execute(request)

    def _exporters(self) -> frozenset[str]:
        return frozenset(item.name for item in self._catalog.snapshot().exporter_capabilities)

    def _inspect(self, scope: InspectionScope) -> ModelFacts:
        return inspect_model(self._files, self._exporters(), scope)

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
        field_path: tuple[str, ...],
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

    def inspect_relationships(self, product: str | None = None, *, identify: bool = False) -> ModelRelationshipsResult:
        """Report how products relate (declared keys, exact parent copies, nesting) without running the project."""
        return model_relationships(
            self._inspect(InspectionScope(product, identify=identify, relationships=True)),
            product=product,
            identify=identify,
        )

    def validate_candidate(
        self, edits: Sequence[CandidateFileEdit], *, product: str | None = None, identify: bool = False
    ) -> CandidateValidationResult:
        """Check project edits and relationships without writing files or executing the model."""
        scope = InspectionScope(product, identify=identify, relationships=True)
        return validate_candidate(self._files, self._build, edits, self._exporters(), scope)

    def apply_candidate(
        self, edits: Sequence[CandidateFileEdit], *, product: str | None = None, identify: bool = False
    ) -> CandidateApplyResult:
        """Write project edits only when the whole candidate validates and every edit names its revision."""
        scope = InspectionScope(product, identify=identify, relationships=True)
        return apply_candidate(self._files, self._build, edits, self._exporters(), scope)

    def build(self) -> BuildResult:
        """Prove the bound project: its datamimic.xml entry against its acceptance/build.json."""
        return self._build.execute()

    def run_output_excerpt(
        self, record_path: str, artifact_path: str, *, offset: int = 0, limit: int = 4000
    ) -> ProjectOutputExcerpt:
        """Read a bounded recorded CSV after validating the run and its output digest."""
        return read_run_output(self._files, record_path, artifact_path, offset=offset, limit=limit)

    def descriptor_excerpt(
        self, *, start_line: int = 1, offset: int | None = None, limit: int = 4_000
    ) -> DescriptorExcerpt:
        """Read a bounded verbatim excerpt; the revision covers the entire file."""
        return self._descriptors.excerpt(start_line=start_line, offset=offset, limit=limit)

    def create_descriptor(self, text: str) -> DescriptorEditResult:
        """Validate and atomically create one absent XML descriptor."""
        return self._descriptors.create(text)

    def edit_descriptor(self, request: DescriptorEditRequest) -> DescriptorEditResult:
        """Replace one exact excerpt without reserializing the descriptor."""
        return self._descriptors.edit(request)

    def lint(self, request: LintRequest) -> LintResult:
        """Lint the entry, then its literal steps with the rules Build applies to them. A graph refusal (a dynamic
        include, say) is Build policy, not a lint finding, so it is left to Build."""
        return self._descriptors.lint(request)

    def dry_run(self, request: RunRequest) -> RunResult:
        return self._raw_xml.execute(request, phase=RunPhase.DRY_RUN)

    def run(self, request: RunRequest) -> RunResult:
        return self._raw_xml.execute(request, phase=RunPhase.RUN)
