# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Thin facade over independently testable authoring use cases."""

from __future__ import annotations

import re
from hashlib import sha256
from itertools import islice
from pathlib import PurePosixPath

from pydantic import JsonValue, TypeAdapter, ValidationError

from datamimic_ce.authoring.application.build import BuildDocumentWorkflow
from datamimic_ce.authoring.application.inspection import inspect_model
from datamimic_ce.authoring.application.project_run import ProjectRunWorkflow
from datamimic_ce.authoring.application.raw_xml import RawXmlUseCase
from datamimic_ce.authoring.application.schema import contract_schemas
from datamimic_ce.authoring.application.use_cases import (
    CompileDocumentUseCase,
    DecompileDocumentUseCase,
    runtime_version,
)
from datamimic_ce.authoring.domain.capabilities import (
    CapabilityDomain,
    CapabilityLookupResult,
    DslCatalogSnapshot,
    RuntimeVersion,
)
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.field_references import FieldReferencesResult
from datamimic_ce.authoring.domain.model_facts import InspectionScope, ModelFacts
from datamimic_ce.authoring.domain.model_overview import INVALID_ID_SCOPE, ModelOverviewResult
from datamimic_ce.authoring.domain.project_run import (
    ProjectRunRecord,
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
from datamimic_ce.authoring.domain.requests import (
    BUILD_PROTOCOL,
    PROJECT_ACCEPTANCE_PATH,
    AuthoringSchemaId,
    BuildRequestV5,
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
    RejectedBuild,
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
        self._descriptor_path = descriptor_path
        self._validator = validator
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
        return TypeAdapter(dict[str, JsonValue]).validate_python(self._descriptor_contract.document_schema())

    def schema(self, schema_id: AuthoringSchemaId) -> dict[str, JsonValue]:
        """Return one enum-addressed schema from the shared generated schema owner."""
        return contract_schemas(self._descriptor_contract).select(schema_id)

    def compile_document(self, request: CompileDocumentRequest) -> CompileDocumentResult:
        return self._compile_document.execute(request)

    def decompile_document(self, request: DecompileDocumentRequest) -> DecompileDocumentResult:
        return self._decompile_document.execute(request)

    def _inspect(self, scope: InspectionScope) -> ModelFacts:
        exporters = frozenset(item.name for item in self._catalog.snapshot().exporter_capabilities)
        return inspect_model(self._files, exporters, scope)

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

    def build(self) -> BuildResult:
        """Prove the bound project: its datamimic.xml entry against its acceptance/build.json."""
        return self._build.execute()

    def _saved_xml(self) -> bytes:
        if self._descriptor_path.suffix.lower() != ".xml":
            raise ValueError("the descriptor must be an XML file")
        return self._files.read_project_file(self._descriptor_path, max_bytes=MAX_AUTHORING_XML_LENGTH)

    def run_output_excerpt(
        self, record_path: str, artifact_path: str, *, offset: int = 0, limit: int = 4000
    ) -> ProjectOutputExcerpt:
        """Read a bounded recorded CSV after validating the run and its output digest."""
        rejected = ProjectOutputExcerpt(outcome="rejected", message="The recorded CSV is unavailable or changed.")
        try:
            record_folder = PurePosixPath(record_path)
            artifact = PurePosixPath(artifact_path)
            if (
                len(record_folder.parts) != 3
                or record_folder.parts[:2] != ("docs", "runs")
                or any(part in (".", "..") for part in record_folder.parts)
                or "\\" in record_path
                or ":" in record_path
                or artifact.is_absolute()
                or len(artifact.parts) < 3
                or artifact.parts[0] != "output"
                or ".." in artifact.parts
                or "\\" in artifact_path
                or ":" in artifact_path
                or artifact.suffix.lower() != ".csv"
                or offset < 0
                or not 1 <= limit <= 8000
            ):
                return rejected
            raw_record = self._files.read_contained_project_file(
                record_folder / "run.json", max_bytes=MAX_AUTHORING_XML_LENGTH
            )
            record = ProjectRunRecord.model_validate_json(raw_record)
            if (
                record.outcome != "completed"
                or record.exit_code != 0
                or not record_folder.name.endswith(f"_{record.task_id}")
            ):
                return rejected
            matches = [item for item in record.outputs if item.path == artifact.as_posix()]
            if len(matches) != 1 or matches[0].sha256 is None:
                return rejected
            raw = self._files.read_contained_project_file(artifact, max_bytes=MAX_AUTHORING_XML_LENGTH)
            if len(raw) != matches[0].bytes or sha256(raw).hexdigest() != matches[0].sha256:
                return rejected
            csv_text = raw.decode("utf-8")
            if offset > len(csv_text):
                return rejected
        except (OSError, ValueError):
            return rejected
        end = offset + limit
        return ProjectOutputExcerpt(
            outcome="read",
            record_path=record_folder.as_posix(),
            artifact_path=artifact.as_posix(),
            artifact_sha256=matches[0].sha256,
            text=csv_text[offset:end],
            offset=offset,
            next_offset=end if end < len(csv_text) else None,
        )

    def _saved_editable_file(self) -> bytes:
        return self._files.read_editable_project_file(self._descriptor_path, max_bytes=MAX_AUTHORING_XML_LENGTH)

    def descriptor_excerpt(
        self, *, start_line: int = 1, offset: int | None = None, limit: int = 4_000
    ) -> DescriptorExcerpt:
        """Read a bounded verbatim excerpt; the revision covers the entire file."""
        try:
            raw = self._saved_editable_file()
            xml = raw.decode("utf-8")
        except (OSError, ValueError):
            return DescriptorExcerpt(
                outcome="rejected", message="Use a readable XML descriptor or acceptance/build.json."
            )
        if offset is None:
            offset = 0
            if start_line > 1:
                newline = next(islice(re.finditer(r"\r\n|\r|\n", xml), start_line - 2, None), None)
                if newline is None:
                    return DescriptorExcerpt(outcome="rejected", message="The requested line is outside the file.")
                offset = newline.end()
        if offset > len(xml):
            return DescriptorExcerpt(outcome="rejected", message="The requested offset is outside the file.")
        end = offset + limit
        return DescriptorExcerpt(
            outcome="read",
            descriptor_path=self._descriptor_path,
            revision=sha256(raw).hexdigest(),
            text=xml[offset:end],
            offset=offset,
            next_offset=end if end < len(xml) else None,
        )

    def create_descriptor(self, text: str) -> DescriptorEditResult:
        """Validate and atomically create one absent XML descriptor."""
        if self._descriptor_path.suffix.lower() != ".xml":
            return DescriptorEditResult(outcome="rejected", message="Creation accepts XML descriptors only.")
        content = text.encode("utf-8")
        if len(content) > MAX_AUTHORING_XML_LENGTH:
            return DescriptorEditResult(outcome="rejected", message="The descriptor exceeds the size limit.")
        validation = self._validator.validate(text)
        if not validation.ok:
            return DescriptorEditResult(outcome="rejected", diagnostics=validation.diagnostics)
        try:
            self._files.create_editable_project_file(self._descriptor_path, content, max_bytes=MAX_AUTHORING_XML_LENGTH)
        except FileExistsError:
            return DescriptorEditResult(outcome="conflict", message="The descriptor already exists.")
        except (OSError, ValueError):
            return DescriptorEditResult(
                outcome="rejected", message="The descriptor could not be created in the POSIX workspace."
            )
        return DescriptorEditResult(
            outcome="created", descriptor_path=self._descriptor_path, revision=sha256(content).hexdigest()
        )

    def edit_descriptor(self, request: DescriptorEditRequest) -> DescriptorEditResult:
        """Replace one exact excerpt without reserializing the descriptor."""
        try:
            raw = self._saved_editable_file()
            xml = raw.decode("utf-8")
            revision = sha256(raw).hexdigest()
            if revision != request.revision:
                return DescriptorEditResult(outcome="conflict", message="The descriptor changed. Read it again.")
            start = xml.find(request.before)
            if start < 0 or xml.find(request.before, start + 1) >= 0 or request.before == request.after:
                return DescriptorEditResult(
                    outcome="rejected", message="The replacement needs one unique changed match."
                )
            candidate = xml[:start] + request.after + xml[start + len(request.before) :]
            updated = candidate.encode("utf-8")
            if len(updated) > MAX_AUTHORING_XML_LENGTH:
                return DescriptorEditResult(outcome="rejected", message="The edit exceeds the descriptor size limit.")
            if self._descriptor_path == PROJECT_ACCEPTANCE_PATH:
                try:
                    BuildRequestV5.model_validate_json(updated)
                except ValidationError as error:
                    rejection = RejectedBuild.from_model_validation(error, prefix=(PROJECT_ACCEPTANCE_PATH.as_posix(),))
                    return DescriptorEditResult(outcome="rejected", diagnostics=rejection.diagnostics)
            else:
                validation = self._validator.validate(candidate)
                if not validation.ok:
                    return DescriptorEditResult(outcome="rejected", diagnostics=validation.diagnostics)
            if not self._files.replace_editable_project_file(
                self._descriptor_path, raw, updated, max_bytes=MAX_AUTHORING_XML_LENGTH
            ):
                return DescriptorEditResult(outcome="conflict", message="The descriptor changed. Read it again.")
        except (OSError, ValueError):
            return DescriptorEditResult(
                outcome="rejected", message="The project file could not be replaced in the POSIX workspace."
            )
        return DescriptorEditResult(
            outcome="updated", descriptor_path=self._descriptor_path, revision=sha256(updated).hexdigest()
        )

    def lint(self, request: LintRequest) -> LintResult:
        """Lint the entry, then its literal steps with the rules Build applies to them. A graph refusal (a dynamic
        include, say) is Build policy, not a lint finding, so it is left to Build."""
        xml = request.xml
        if xml is None:
            try:
                xml = self._saved_xml().decode("utf-8")
            except (OSError, ValueError):
                return LintResult.from_input_error("The saved XML descriptor is unreadable or exceeds the size limit.")
        result = self._validator.validate(xml)
        graph = self._validator.include_graph(xml, collect=True)
        steps = tuple(item for item in graph.diagnostics if item.rule is not None)
        return LintResult(
            ok=result.ok and not any(item.severity == "error" for item in steps),
            include_analysis_complete=graph.entry_xml is not None,
            include_analysis_diagnostics=tuple(item for item in graph.diagnostics if item.rule is None),
            diagnostics=(*result.diagnostics, *steps),
        )

    def dry_run(self, request: RunRequest) -> RunResult:
        return self._raw_xml.execute(request, phase=RunPhase.DRY_RUN)

    def run(self, request: RunRequest) -> RunResult:
        return self._raw_xml.execute(request, phase=RunPhase.RUN)
