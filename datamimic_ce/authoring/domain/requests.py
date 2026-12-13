# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Request and result envelopes for the Authoring use-case boundary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal, Self

from pydantic import (
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from .capture import CapturedProducts, ProductCaptureEvidence, SmokeExportCapture
from .common import (
    MAX_AUTHORING_MAX_COUNT,
    MAX_AUTHORING_XML_LENGTH,
    AuthoringModel,
    NonEmptyStrictStr,
    NonNegativeStrictInt,
    WorkspaceDescriptorPath,
    validate_workspace_descriptor_path,
)
from .coverage import BuildCoverage, ListedExpectations
from .diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from .dm_json import DmJsonDocumentV1
from .environments import ConfiguredEnvironmentBinding
from .expectations import ExpectationIntent, expectation_identity
from .include_sites import XML_SUFFIX
from .proof import (
    AcceptanceRequirement,
    BuildVerificationEvidence,
    BuildVerificationOptions,
    ProductRoleDeclaration,
    VerificationGateStatus,
)
from .rule_catalog import RuleSeverity

DescriptorRevision = Annotated[StrictStr, Field(pattern=r"^[a-f0-9]{64}$")]
DescriptorLine = Annotated[StrictInt, Field(ge=1)]
DescriptorOffset = Annotated[StrictInt, Field(ge=0)]
DescriptorExcerptLength = Annotated[StrictInt, Field(ge=1, le=8_000)]
_EXCERPT_RANGE = TypeAdapter(tuple[DescriptorLine, DescriptorOffset, DescriptorExcerptLength])


class ExcerptOutcome(StrEnum):
    READ = "read"
    REJECTED = "rejected"


class EditOutcome(StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    REJECTED = "rejected"
    CONFLICT = "conflict"


class BuildOutcome(StrEnum):
    READY = "ready"
    READY_WITH_GAPS = "ready_with_gaps"


def valid_excerpt_range(*, offset: int, limit: int, start_line: int = 1) -> bool:
    """Direct Python calls must satisfy the same strict bounds as transport requests."""
    try:
        _EXCERPT_RANGE.validate_python((start_line, offset, limit))
    except ValidationError:
        return False
    return True


class DescriptorExcerpt(AuthoringModel):
    outcome: Literal[ExcerptOutcome.READ, ExcerptOutcome.REJECTED]
    descriptor_path: WorkspaceDescriptorPath | None = None
    revision: DescriptorRevision | None = None
    text: str | None = None
    offset: int | None = None
    next_offset: int | None = None
    message: str | None = None


class ProjectOutputExcerpt(AuthoringModel):
    """A bounded view of a recorded CSV, verified against the run record."""

    outcome: Literal[ExcerptOutcome.READ, ExcerptOutcome.REJECTED]
    record_path: StrictStr | None = None
    artifact_path: StrictStr | None = None
    artifact_sha256: StrictStr | None = None
    text: StrictStr | None = None
    offset: NonNegativeStrictInt | None = None
    next_offset: NonNegativeStrictInt | None = None
    message: StrictStr | None = None


class DescriptorEditRequest(AuthoringModel):
    revision: DescriptorRevision
    before: Annotated[NonEmptyStrictStr, Field(max_length=12_000)]
    after: Annotated[StrictStr, Field(max_length=12_000)]


class DescriptorEditResult(AuthoringModel):
    outcome: Literal[EditOutcome.CREATED, EditOutcome.UPDATED, EditOutcome.REJECTED, EditOutcome.CONFLICT]
    descriptor_path: WorkspaceDescriptorPath | None = None
    revision: DescriptorRevision | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    message: str | None = None


class LintRequest(AuthoringModel):
    xml: NonEmptyStrictStr | None = Field(default=None, description="Omit to lint a saved XML descriptor.")
    descriptor_path: StrictStr | None = Field(
        default=None,
        description="Project-relative POSIX path of the XML descriptor, without '..'. "
        "If XML and path are both omitted, lint the saved datamimic.xml entry.",
    )


class IncludedDescriptor(AuthoringModel):
    """One file of an entry's literal include graph, read from the bound workspace. ``xml`` is the step as
    analysis reads it, with target placeholders resolved; ``sha256`` binds the bytes that were read."""

    uri: NonEmptyStrictStr
    xml: NonEmptyStrictStr
    sha256: NonEmptyStrictStr


class IncludeGraphResult(AuthoringModel):
    """The ``.xml`` steps an entry includes, in execution order, or why the graph is not provable."""

    ok: StrictBool
    descriptors: tuple[IncludedDescriptor, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    # The entry as analysis reads it: target placeholders resolved from the project's .properties includes.
    entry_xml: str | None = None


class LintResult(AuthoringModel):
    ok: StrictBool
    include_analysis_complete: StrictBool | None = None
    include_analysis_diagnostics: tuple[Diagnostic, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    @staticmethod
    def from_model_validation(error: ValidationError) -> LintResult:
        from .validation import validation_diagnostics

        return LintResult(ok=False, diagnostics=validation_diagnostics(error))

    @classmethod
    def from_input_error(cls, message: str) -> LintResult:
        from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic

        return cls(
            ok=False,
            diagnostics=(catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL),),
        )


class ReferenceTopic(StrEnum):
    OVERVIEW = "overview"
    ASSEMBLY = "assembly"
    RULES = "rules"
    EXPECTATIONS = "expectations"
    EXAMPLES = "examples"
    LEARNING = "learning"


class AuthoringSchemaId(StrEnum):
    """Stable names for focused public Authoring schema discovery."""

    DM_JSON_DOCUMENT_V1 = "dm_json_document_v1"
    LINT_REQUEST = "lint_request"
    DM_JSON_NODE_V1 = "dm_json_node_v1"
    COMPILE_DOCUMENT_REQUEST = "compile_document_request"
    COMPILE_DOCUMENT_RESULT = "compile_document_result"
    DECOMPILE_DOCUMENT_REQUEST = "decompile_document_request"
    DECOMPILE_DOCUMENT_RESULT = "decompile_document_result"
    READY_BUILD = "ready_build"
    REJECTED_BUILD = "rejected_build"
    BUILD_REQUEST_V5 = "build_request_v5"
    EXPECTATION_INTENT = "expectation_intent"
    ENVIRONMENT_BINDING = "environment_binding"
    DIAGNOSTIC = "diagnostic"
    BUILD_RESULT = "build_result"
    MODEL_OVERVIEW_RESULT_V1 = "model_overview_result_v1"
    FIELD_REFERENCES_RESULT_V1 = "field_references_result_v1"


class ReferenceRequest(AuthoringModel):
    """Typed navigation over the model-derived authoring catalog."""

    topic: ReferenceTopic = ReferenceTopic.OVERVIEW
    name: NonEmptyStrictStr | None = None


DEFAULT_AUTHORING_MAX_COUNT = 10
DEFAULT_AUTHORING_SAMPLE_ROWS = 5
DEFAULT_AUTHORING_DESCRIPTOR_PATH = PurePosixPath("model.xml")
# A project is a directory: its entry descriptor and the acceptance Build proves it against sit at fixed paths.
PROJECT_ENTRY_PATH = PurePosixPath("datamimic.xml")
PROJECT_ACCEPTANCE_PATH = PurePosixPath("acceptance/build.json")


def validate_editable_project_path(path: PurePosixPath) -> PurePosixPath:
    """Only existing descriptors and the canonical Build contract are editable."""
    validate_workspace_descriptor_path(path)
    if path != PROJECT_ACCEPTANCE_PATH and path.suffix.lower() != XML_SUFFIX:
        raise ValueError("use an XML descriptor or acceptance/build.json")
    return path


# The Build contract a client can rely on; keep equal to BuildRequestV5.version.
BUILD_PROTOCOL = "5.0"


class BuildRequestV5(AuthoringModel):
    """The project's acceptance, read from ``acceptance/build.json``; the project files are the model."""

    version: Literal["5.0"] = "5.0"
    expectations: tuple[ExpectationIntent, ...] = ()
    environment_bindings: tuple[ConfiguredEnvironmentBinding, ...] = ()
    product_roles: tuple[ProductRoleDeclaration, ...] = ()
    acceptance_requirements: tuple[AcceptanceRequirement, ...] = ()
    verification: BuildVerificationOptions = Field(default_factory=BuildVerificationOptions)
    max_count: StrictInt | None = Field(
        default=None,
        ge=1,
        le=MAX_AUTHORING_MAX_COUNT,
        description=(
            "Limit for the captured rows of all products together. Omit it: when every product has a literal "
            "count, or reads a memstore back from a literal producer, Build uses the declared total (at least "
            f"{DEFAULT_AUTHORING_MAX_COUNT}, at most {MAX_AUTHORING_MAX_COUNT}; every <condition> branch counts "
            f"in full); otherwise {DEFAULT_AUTHORING_MAX_COUNT}."
        ),
    )
    sample_rows: StrictInt = Field(default=DEFAULT_AUTHORING_SAMPLE_ROWS, ge=1, le=50)

    @model_validator(mode="after")
    def expectations_are_unique(self) -> BuildRequestV5:
        if len(self.expectations) != len({expectation_identity(item) for item in self.expectations}):
            raise ValueError("build expectations must be unique")
        return self

    def taught_form(self, mode: str) -> dict[str, object]:
        """The file as a starter teaches it: max_count omitted, never null.

        CE before #426 and EE Build v4 reject a null max_count."""
        return self.model_dump(mode=mode, exclude_none=True)

    def capture_limit(self, declared_rows: int | None) -> int:
        """The explicit max_count; else the declared total of rows, kept between the default and the ceiling."""
        if self.max_count is not None:
            return self.max_count
        if declared_rows is None:
            return DEFAULT_AUTHORING_MAX_COUNT
        return min(max(DEFAULT_AUTHORING_MAX_COUNT, declared_rows), MAX_AUTHORING_MAX_COUNT)


class RunRequest(AuthoringModel):
    xml: NonEmptyStrictStr
    descriptor_path: WorkspaceDescriptorPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH
    max_count: StrictInt = Field(default=DEFAULT_AUTHORING_MAX_COUNT, ge=1, le=MAX_AUTHORING_MAX_COUNT)
    sample_rows: StrictInt = Field(default=DEFAULT_AUTHORING_SAMPLE_ROWS, ge=1, le=50)
    allow_side_effects: StrictBool = False
    timeout_seconds: StrictInt = Field(default=30, ge=1, le=120)


class RunPhase(StrEnum):
    LINT = "lint"
    DRY_RUN = "dry_run"
    RUN = "run"


class ProductEvidence(AuthoringModel):
    """Bounded, deterministic sample evidence for one authored product."""

    name: NonEmptyStrictStr
    count: NonNegativeStrictInt
    rows: tuple[dict[str, JsonValue], ...] = ()
    capture: ProductCaptureEvidence | None = None


class RunResult(AuthoringModel):
    ok: StrictBool
    phase: RunPhase = Field(
        description="The operation that was asked for: lint when the XML failed lint, else dry_run or run. It does "
        "not name the step that failed: read the phase of each diagnostic."
    )
    products: tuple[ProductEvidence, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()

    @staticmethod
    def from_model_validation(error: ValidationError, phase: RunPhase) -> RunResult:
        from .validation import validation_diagnostics

        return RunResult(ok=False, phase=phase, diagnostics=validation_diagnostics(error))

    @classmethod
    def from_input_error(cls, message: str, phase: RunPhase) -> RunResult:
        from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic

        return cls(
            ok=False,
            phase=phase,
            diagnostics=(catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL),),
        )


HexSha256 = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]


class CompileDocumentRequest(AuthoringModel):
    """Compile one agent-only DM JSON descriptor at its canonical project path."""

    document: DmJsonDocumentV1
    descriptor_path: WorkspaceDescriptorPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH


class DecompileDocumentRequest(AuthoringModel):
    """Decompile one persisted XML descriptor without inventing Build Expectations."""

    xml: NonEmptyStrictStr
    descriptor_path: WorkspaceDescriptorPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH


class CompiledDocumentArtifact(AuthoringModel):
    """Canonical descriptor artifact; Expectations deliberately do not appear here."""

    document: DmJsonDocumentV1
    compiled_xml: NonEmptyStrictStr
    xml_sha256: HexSha256
    semantic_sha256: HexSha256
    ce_version: NonEmptyStrictStr
    python_version: NonEmptyStrictStr = "unknown"
    commit: NonEmptyStrictStr | None = None


class ReadyCompileDocument(AuthoringModel):
    outcome: Literal["ready"] = "ready"
    document_schema: Literal[AuthoringSchemaId.DM_JSON_DOCUMENT_V1] = AuthoringSchemaId.DM_JSON_DOCUMENT_V1
    artifact: CompiledDocumentArtifact
    diagnostics: tuple[Diagnostic, ...] = ()


class RejectedCompileDocument(AuthoringModel):
    outcome: Literal["rejected"] = "rejected"
    phase: Literal[DiagnosticPhase.COMPILE, DiagnosticPhase.XML]
    diagnostics: tuple[Diagnostic, ...] = Field(min_length=1)

    @staticmethod
    def from_model_validation(error: ValidationError) -> RejectedCompileDocument:
        from .validation import validation_diagnostics

        phase: Literal[DiagnosticPhase.COMPILE] = DiagnosticPhase.COMPILE
        return RejectedCompileDocument(phase=phase, diagnostics=validation_diagnostics(error, phase=phase))

    @classmethod
    def from_input_error(cls, message: str) -> RejectedCompileDocument:
        from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic

        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.COMPILE)
        return cls(phase=DiagnosticPhase.COMPILE, diagnostics=(diagnostic,))


CompileDocumentResult = Annotated[
    ReadyCompileDocument | RejectedCompileDocument,
    Field(discriminator="outcome"),
]


class ReadyDecompileDocument(AuthoringModel):
    outcome: Literal["ready"] = "ready"
    document_schema: Literal[AuthoringSchemaId.DM_JSON_DOCUMENT_V1] = AuthoringSchemaId.DM_JSON_DOCUMENT_V1
    document: DmJsonDocumentV1
    source_xml_sha256: HexSha256
    canonical_xml_sha256: HexSha256
    semantic_sha256: HexSha256
    ce_version: NonEmptyStrictStr
    python_version: NonEmptyStrictStr = "unknown"
    commit: NonEmptyStrictStr | None = None
    diagnostics: tuple[Diagnostic, ...] = ()


class RejectedDecompileDocument(AuthoringModel):
    outcome: Literal["rejected"] = "rejected"
    phase: Literal[DiagnosticPhase.XML, DiagnosticPhase.DECOMPILE]
    diagnostics: tuple[Diagnostic, ...] = Field(min_length=1)

    @staticmethod
    def from_model_validation(error: ValidationError) -> RejectedDecompileDocument:
        from .validation import validation_diagnostics

        phase: Literal[DiagnosticPhase.DECOMPILE] = DiagnosticPhase.DECOMPILE
        return RejectedDecompileDocument(phase=phase, diagnostics=validation_diagnostics(error, phase=phase))

    @classmethod
    def from_input_error(cls, message: str) -> RejectedDecompileDocument:
        from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic

        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.DECOMPILE)
        return cls(phase=DiagnosticPhase.DECOMPILE, diagnostics=(diagnostic,))


DecompileDocumentResult = Annotated[
    ReadyDecompileDocument | RejectedDecompileDocument,
    Field(discriminator="outcome"),
]


class ProjectFileDigest(AuthoringModel):
    """One project file the proof depends on, by workspace path and content hash."""

    path: WorkspaceDescriptorPath
    sha256: HexSha256


class BuildArtifact(AuthoringModel):
    """The project files a build proved, each bound by its digest: changing any of them voids the proof.

    ``commit`` is null when the installed package does not name a source commit.
    """

    files: tuple[ProjectFileDigest, ...] = Field(min_length=2)
    ce_version: NonEmptyStrictStr
    python_version: NonEmptyStrictStr = "unknown"
    commit: NonEmptyStrictStr | None = None

    @model_validator(mode="after")
    def files_are_sorted_and_unique(self) -> BuildArtifact:
        paths = [item.path for item in self.files]
        if paths != sorted(set(paths)):
            raise ValueError("project file digests must be sorted by path and unique")
        return self


class ValidatedReviewArtifact(BuildArtifact):
    """Reviewable compiler output that failed bounded Evidence and cannot be committed."""

    assurance: Literal["validated_not_ready"] = "validated_not_ready"


class SourceAccessEvidence(AuthoringModel):
    """Observed source-router requests, without locators or connection facts."""

    source_type: NonEmptyStrictStr
    requests: StrictInt = Field(ge=1)


class PlannedOperation(AuthoringModel):
    """A table that a run creates when it is missing (createTable); Build shows it and executes nothing."""

    client: NonEmptyStrictStr
    entity: NonEmptyStrictStr
    ddl: NonEmptyStrictStr = Field(
        description="The CREATE TABLE statement for the client's dbms, from the rows Build captured. The run creates "
        "the table when it is missing and fails when an existing table lacks a written column or has another "
        "primary key."
    )


class BuildAssurance(AuthoringModel):
    """Closed proof scope carried only by an honest ReadyBuild."""

    scope: Literal["declared_model_bounded"] = "declared_model_bounded"
    mode: Literal["local_bounded", "target_isolated"]
    source_accesses: tuple[SourceAccessEvidence, ...] = ()


class RejectedBuild(AuthoringModel):
    outcome: Literal["rejected"] = "rejected"
    phase: DiagnosticPhase
    diagnostics: tuple[Diagnostic, ...] = Field(min_length=1)
    review_artifact: ValidatedReviewArtifact | None = None
    evidence: tuple[ProductEvidence, ...] = ()
    expectations: ListedExpectations = Field(
        default_factory=lambda: ListedExpectations(total=0, truncated=False, items=()),
        description="The expectations that Build projected, each with its result; empty when Build stopped before it "
        "projected the acceptance. The result is that of the first run; when the replay differs, a passed check is "
        "shown as not_evaluated.",
    )
    verification: BuildVerificationEvidence = Field(default_factory=BuildVerificationEvidence)

    @model_validator(mode="after")
    def review_artifact_matches_phase(self) -> RejectedBuild:
        if self.phase is DiagnosticPhase.EVIDENCE and self.review_artifact is None:
            raise ValueError("evidence rejections require a validated review artifact")
        if self.phase is not DiagnosticPhase.EVIDENCE and self.review_artifact is not None:
            raise ValueError("only evidence rejections may carry a validated review artifact")
        return self

    @classmethod
    def from_input_error(cls, message: str, remediation: str | None = None) -> RejectedBuild:
        from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic

        phase = DiagnosticPhase.MODEL
        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=phase, remediation=remediation)
        return cls(phase=phase, diagnostics=(diagnostic,))

    @classmethod
    def from_model_validation(cls, error: ValidationError, *, prefix: tuple[str, ...] = ()) -> RejectedBuild:
        from datamimic_ce.authoring.domain.validation import validation_diagnostics

        locations = tuple(item.get("loc", ()) for item in error.errors())
        binding_only = bool(locations) and all(
            location and location[0] == "environment_bindings" for location in locations
        )
        phase = DiagnosticPhase.ENVIRONMENT_BINDING if binding_only else DiagnosticPhase.MODEL
        remediation = (
            "Repair the host-owned environment binding at the reported path."
            if binding_only
            else "Repair the canonical authoring model at the reported path."
        )
        return cls(
            phase=phase,
            diagnostics=validation_diagnostics(error, prefix=prefix, phase=phase, remediation=remediation),
        )


class _ProvenBuild(AuthoringModel):
    """What a passed proof carries; the coverage decides the outcome (`ready` or `ready_with_gaps`)."""

    artifact: BuildArtifact
    assurance: BuildAssurance
    evidence: tuple[ProductEvidence, ...] = Field(min_length=1)
    coverage: BuildCoverage = Field(
        description=(
            "What this Build did not check. Close each gap, and each warning in diagnostics, before you report success."
        )
    )
    expectations: ListedExpectations = Field(
        description="Each expectation of the acceptance, declared or derived, with its result in the first run. Above "
        "the cap, failed checks come first, then declared ones, then derived ones."
    )
    verification: BuildVerificationEvidence = Field(default_factory=BuildVerificationEvidence)
    diagnostics: tuple[Diagnostic, ...] = ()
    planned_operations: tuple[PlannedOperation, ...] = Field(
        default=(), description="The createTable tables a run creates when they are missing; Build creates none."
    )

    @model_validator(mode="after")
    def expectations_match_coverage(self) -> Self:
        if self.expectations.total != self.coverage.expectation_count:
            raise ValueError("the listed expectations must count the expectations of coverage")
        return self

    @model_validator(mode="after")
    def reject_error_diagnostics(self) -> Self:
        if any(diagnostic.severity == RuleSeverity.ERROR for diagnostic in self.diagnostics):
            raise ValueError("ready builds cannot contain error diagnostics")
        if any(
            gate.status in {VerificationGateStatus.FAILED, VerificationGateStatus.BLOCKED}
            for gate in (self.verification.smoke_export, self.verification.deterministic_replay)
        ):
            raise ValueError("ready builds cannot contain failed or blocked verification")
        if any(
            item.capture is None or not item.capture.complete or item.capture.observed != item.count
            for item in self.evidence
        ):
            raise ValueError("ready builds require complete capture provenance for every product")
        return self


class ReadyBuild(_ProvenBuild):
    """A passed proof whose coverage has no open gap."""

    outcome: Literal[BuildOutcome.READY] = BuildOutcome.READY
    # Redeclared: ArchKeel does not follow a field that a public class inherits from the private base.
    assurance: BuildAssurance

    @model_validator(mode="after")
    def coverage_has_no_gap(self) -> Self:
        if self.coverage.has_gaps:
            raise ValueError("a ready build has no open coverage gap; the outcome is ready_with_gaps")
        return self


class ReadyWithGapsBuild(_ProvenBuild):
    """A passed proof whose coverage has open gaps; success is not reported until each gap is fixed or explained."""

    outcome: Literal[BuildOutcome.READY_WITH_GAPS] = BuildOutcome.READY_WITH_GAPS
    action_required: str = Field(
        description="The count and the name of each open coverage gap. Do not report success until each is fixed."
    )

    @model_validator(mode="after")
    def coverage_has_gaps(self) -> Self:
        if not self.coverage.has_gaps:
            raise ValueError("a build without an open coverage gap is ready, not ready_with_gaps")
        if self.action_required != self.coverage.action_required():
            raise ValueError("action_required must state the open gaps of coverage")
        return self


def proven_build(
    *,
    artifact: BuildArtifact,
    assurance: BuildAssurance,
    evidence: tuple[ProductEvidence, ...],
    coverage: BuildCoverage,
    expectations: ListedExpectations,
    verification: BuildVerificationEvidence,
    diagnostics: tuple[Diagnostic, ...],
    planned_operations: tuple[PlannedOperation, ...] = (),
) -> ReadyBuild | ReadyWithGapsBuild:
    """The outcome of a passed proof: `ready` for a clean coverage, `ready_with_gaps` for an open gap."""
    action_required = coverage.action_required()
    if action_required is None:
        return ReadyBuild(
            artifact=artifact,
            assurance=assurance,
            evidence=evidence,
            coverage=coverage,
            expectations=expectations,
            verification=verification,
            diagnostics=diagnostics,
            planned_operations=planned_operations,
        )
    return ReadyWithGapsBuild(
        artifact=artifact,
        assurance=assurance,
        evidence=evidence,
        coverage=coverage,
        expectations=expectations,
        verification=verification,
        diagnostics=diagnostics,
        planned_operations=planned_operations,
        action_required=action_required,
    )


BuildResult = Annotated[ReadyBuild | ReadyWithGapsBuild | RejectedBuild, Field(discriminator="outcome")]


class BoundedExecutionRequest(AuthoringModel):
    xml: NonEmptyStrictStr = Field(max_length=MAX_AUTHORING_XML_LENGTH)
    descriptor_path: WorkspaceDescriptorPath = DEFAULT_AUTHORING_DESCRIPTOR_PATH
    max_count: StrictInt = Field(default=DEFAULT_AUTHORING_MAX_COUNT, ge=1, le=MAX_AUTHORING_MAX_COUNT)
    allow_side_effects: StrictBool = False
    timeout_seconds: StrictInt = Field(default=30, ge=1, le=120)
    environment_properties: tuple[tuple[NonEmptyStrictStr, StrictStr], ...] = ()
    smoke_export: StrictBool = False
    # PYTHONHASHSEED of the child process; None inherits the caller's environment.
    hash_seed: StrictInt | None = Field(default=None, ge=0, le=4294967295)


class BoundedExecutionStatus(StrEnum):
    PASSED = "passed"
    SMOKE_FAILED = "smoke_failed"
    FAILED = "failed"
    STOPPED_BY_ASSERT = "stopped_by_assert"


@dataclass(frozen=True)
class BoundedExecutionEvidence:
    """Validated full execution evidence, kept inside the application boundary."""

    status: BoundedExecutionStatus
    captured: CapturedProducts
    diagnostics: tuple[Diagnostic, ...] = ()
    smoke_export: SmokeExportCapture = SmokeExportCapture.not_requested()
    source_accesses: tuple[SourceAccessEvidence, ...] = ()
    # Workspace files the run opened for reading, hashed from the private copy it read them from.
    files: tuple[ProjectFileDigest, ...] = ()
    planned_operations: tuple[PlannedOperation, ...] = ()

    @property
    def ok(self) -> bool:
        return self.status is BoundedExecutionStatus.PASSED

    @property
    def base_run_ok(self) -> bool:
        return self.status in (BoundedExecutionStatus.PASSED, BoundedExecutionStatus.SMOKE_FAILED)

    @property
    def stopped_by_assert(self) -> bool:
        return self.status is BoundedExecutionStatus.STOPPED_BY_ASSERT
