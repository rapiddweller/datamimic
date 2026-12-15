# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""One Build of a project: its files, their bounded CE evidence and optional gates."""

from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

from pydantic import ValidationError

from datamimic_ce.authoring.application.use_cases import _artifact_provenance, _codec_diagnostic
from datamimic_ce.authoring.domain.acceptance_contract import AcceptanceSpecV1, build_coverage
from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.build_verification import (
    blocked_verification,
    replay_evidence,
    replay_failure_reason,
    smoke_export_evidence,
    unseeded_replay_evidence,
    writes_external_targets,
)
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_MAX_COUNT, MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.coverage import ExpectationResult, unread_data_files
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringCodecDiagnosticCode,
    AuthoringRuleId,
    Diagnostic,
    DiagnosticPhase,
)
from datamimic_ce.authoring.domain.dm_json import DmJsonCodecError, DmJsonDocumentV1, iter_dm_json_nodes
from datamimic_ce.authoring.domain.proof import (
    BuildVerificationEvidence,
    BuildVerificationOptions,
    DeterministicReplayEvidence,
    VerificationGateStatus,
)
from datamimic_ce.authoring.domain.requests import (
    PROJECT_ACCEPTANCE_PATH,
    PROJECT_ENTRY_PATH,
    BoundedExecutionRequest,
    BuildArtifact,
    BuildAssurance,
    BuildRequestV5,
    BuildResult,
    IncludeGraphResult,
    ProjectFileDigest,
    RejectedBuild,
    ValidatedReviewArtifact,
    proven_build,
)
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.domain.script_semantics import replay_causes
from datamimic_ce.authoring.ports import (
    BoundedExecutionPolicy,
    BoundedExecutor,
    DescriptorValidator,
    DmJsonDescriptorContract,
    ProjectReader,
    ProjectWorkspace,
)
from datamimic_ce.authoring.projection.evidence import sample_evidence

# Every seeded Build replays under three more fixed hash seeds (#425): a set of strings iterates in an order that
# follows the hash seed, so a script that depends on it gives other rows. Fixed seeds give the same outcome on every
# attempt. Limitation: a set whose order agrees under all four seeds stays hidden: about 1 in 8 two-element sets
# (measured 12.5 % of 2000, against 49 % with two seeds). Each extra seed halves that and costs one bounded run.
_FIRST_RUN_HASH_SEED = 1
_REPLAY_HASH_SEEDS = (2, 3, 4)
_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


def _errors_first(diagnostics: tuple[Diagnostic, ...]) -> tuple[Diagnostic, ...]:
    """An agent reads the failure before a hint such as DM315, whatever channel produced either (#486)."""
    return tuple(sorted(diagnostics, key=lambda item: _SEVERITY_ORDER.get(item.severity, 3)))


@dataclass(frozen=True)
class _Preflight:
    request: BuildRequestV5
    acceptance: AcceptanceSpecV1
    document: DmJsonDocumentV1
    steps: tuple[DmJsonDocumentV1, ...]
    execution: BoundedExecutionRequest
    verification: BuildVerificationOptions
    files: tuple[ProjectFileDigest, ...]
    diagnostics: tuple[Diagnostic, ...]
    deferred: tuple[Diagnostic, ...]


def _read_acceptance(files: ProjectReader) -> tuple[BuildRequestV5, bytes] | RejectedBuild:
    try:
        acceptance_bytes = files.read_project_file(PROJECT_ACCEPTANCE_PATH)
        return BuildRequestV5.model_validate_json(acceptance_bytes), acceptance_bytes
    except ValidationError as error:
        return RejectedBuild.from_model_validation(error, prefix=(PROJECT_ACCEPTANCE_PATH.as_posix(),))
    except (OSError, ValueError):
        return RejectedBuild.from_input_error(
            "The project has no readable acceptance/build.json.",
            remediation=(
                "Write acceptance/build.json beside datamimic.xml with one expectation for each product, for "
                'example {"version": "5.0", "expectations": [{"kind": "exact_count", "subject": '
                '{"kind": "product", "product": "orders"}, "count": 10}]}. '
                "For a starter project, run `datamimic init PROJECT` or `datamimic authoring init PROJECT`."
            ),
        )


def _read_entry(files: ProjectReader) -> tuple[str, bytes] | RejectedBuild:
    try:
        entry_bytes = files.read_project_file(PROJECT_ENTRY_PATH)
        xml = str(entry_bytes, "utf-8")
    except (OSError, ValueError):
        return RejectedBuild.from_input_error("The project has no readable UTF-8 datamimic.xml entry.")
    if len(xml) > MAX_AUTHORING_XML_LENGTH:
        return RejectedBuild(
            phase=DiagnosticPhase.POLICY,
            diagnostics=(
                catalog_diagnostic(
                    AuthoringRuleId.LIMIT,
                    "Descriptor exceeds the bounded XML size limit.",
                    phase=DiagnosticPhase.POLICY,
                    path=("descriptor", PROJECT_ENTRY_PATH.as_posix()),
                    expected=MAX_AUTHORING_XML_LENGTH,
                    actual=len(xml),
                ),
            ),
        )
    return xml, entry_bytes


@dataclass(frozen=True, slots=True)
class BuildPreflight:
    """Check a project or candidate using the same codec, validator and execution policy."""

    _contract: DmJsonDescriptorContract
    _validator: DescriptorValidator
    _policy: BoundedExecutionPolicy

    def check(self, files: ProjectReader, *, overlay: ProjectReader | None = None) -> _Preflight | RejectedBuild:
        if overlay is not None:
            files = overlay
        acceptance_input = _read_acceptance(files)
        if isinstance(acceptance_input, RejectedBuild):
            acceptance_diagnostics = acceptance_input.diagnostics
            request = None
        else:
            request, acceptance_bytes = acceptance_input
            acceptance_diagnostics = ()
        entry = _read_entry(files)
        if isinstance(entry, RejectedBuild):
            return RejectedBuild(
                phase=acceptance_input.phase if isinstance(acceptance_input, RejectedBuild) else entry.phase,
                diagnostics=(*acceptance_diagnostics, *entry.diagnostics),
                verification=blocked_verification(request.verification, "The project entry cannot be checked.")
                if request is not None
                else entry.verification,
            )
        xml, entry_bytes = entry
        lint, graph = self._validator.validate_project(xml, files=overlay)
        if request is None or not lint.ok or not graph.ok:
            diagnostics = (
                *acceptance_diagnostics,
                *lint.diagnostics,
                *graph.diagnostics,
            )
            return RejectedBuild(
                phase=next(item.phase for item in diagnostics if item.severity == RuleSeverity.ERROR),
                diagnostics=_errors_first(diagnostics),
                verification=blocked_verification(request.verification, "Project preflight failed.")
                if request is not None
                else BuildVerificationEvidence(),
            )

        decoded = self._decode(xml, graph, request.verification)
        if isinstance(decoded, RejectedBuild):
            return decoded
        document, steps = decoded
        return self._plan(
            request,
            xml,
            document,
            steps,
            files=(
                ProjectFileDigest(path=PROJECT_ACCEPTANCE_PATH, sha256=sha256(acceptance_bytes).hexdigest()),
                ProjectFileDigest(path=PROJECT_ENTRY_PATH, sha256=sha256(entry_bytes).hexdigest()),
                *(ProjectFileDigest(path=PurePosixPath(step.uri), sha256=step.sha256) for step in graph.descriptors),
            ),
            diagnostics=(*lint.diagnostics, *graph.diagnostics),
        )

    def _decode(
        self, xml: str, graph: IncludeGraphResult, verification: BuildVerificationOptions
    ) -> tuple[DmJsonDocumentV1, tuple[tuple[str, DmJsonDocumentV1], ...]] | RejectedBuild:
        try:
            document = self._contract.decompile(xml if graph.entry_xml is None else graph.entry_xml)
        except DmJsonCodecError as error:
            return RejectedBuild(
                phase=DiagnosticPhase.DECOMPILE,
                diagnostics=(
                    _codec_diagnostic(
                        error,
                        code=AuthoringCodecDiagnosticCode.DECOMPILE_UNSUPPORTED,
                        phase=DiagnosticPhase.DECOMPILE,
                        remediation="Rewrite the entry using supported DSL elements.",
                    ),
                ),
                verification=blocked_verification(verification, "The entry is not provable."),
            )
        decoded: list[tuple[str, DmJsonDocumentV1]] = []
        for step in graph.descriptors:
            try:
                decoded.append((step.uri, self._contract.decompile(step.xml)))
            except DmJsonCodecError as error:
                diagnostic = _codec_diagnostic(
                    error,
                    code=AuthoringCodecDiagnosticCode.DECOMPILE_UNSUPPORTED,
                    phase=DiagnosticPhase.DECOMPILE,
                    remediation="Rewrite the included step using supported DSL elements.",
                )
                return RejectedBuild(
                    phase=DiagnosticPhase.DECOMPILE,
                    diagnostics=(diagnostic.relocated(("include", step.uri, *diagnostic.path)),),
                    verification=blocked_verification(verification, "An included step is not provable."),
                )
        return document, tuple(decoded)

    def _plan(
        self,
        request: BuildRequestV5,
        xml: str,
        document: DmJsonDocumentV1,
        steps: tuple[tuple[str, DmJsonDocumentV1], ...],
        *,
        files: tuple[ProjectFileDigest, ...],
        diagnostics: tuple[Diagnostic, ...],
    ) -> _Preflight | RejectedBuild:
        from datamimic_ce.authoring.domain.acceptance_contract import AcceptanceProjectionError
        from datamimic_ce.authoring.domain.acceptance_evaluation import list_expectations
        from datamimic_ce.authoring.domain.environment_bindings import validate_environment_bindings
        from datamimic_ce.authoring.projection.acceptance import project_acceptance

        binding_diagnostics = validate_environment_bindings(document, request.environment_bindings)
        if binding_diagnostics:
            return RejectedBuild(
                phase=DiagnosticPhase.ENVIRONMENT_BINDING,
                diagnostics=binding_diagnostics,
                verification=blocked_verification(request.verification, "Environment binding failed."),
            )
        verification_options = (
            BuildVerificationOptions(smoke_export=request.verification.smoke_export, deterministic_replay=True)
            if document.root.properties.get("rng_seed") is not None
            else request.verification
        )
        step_documents = tuple(step for _, step in steps)
        policy_diagnostics = (
            *self._policy.diagnostics(document, step_documents),
            *(
                diagnostic.relocated(("include", uri, *diagnostic.path[1:]))
                for index, (uri, step) in enumerate(steps)
                for diagnostic in self._policy.diagnostics(
                    step, (document, *step_documents[:index], *step_documents[index + 1 :])
                )
            ),
        )
        if policy_diagnostics:
            return RejectedBuild(
                phase=DiagnosticPhase.POLICY,
                diagnostics=policy_diagnostics,
                verification=blocked_verification(verification_options, "Bounded policy refused this descriptor."),
            )
        try:
            acceptance = project_acceptance(request, document, steps)
        except AcceptanceProjectionError as error:
            return RejectedBuild(
                phase=DiagnosticPhase.EXPECTATION,
                diagnostics=error.diagnostics,
                verification=blocked_verification(verification_options, "Expectation projection failed."),
            )

        # Deferred behind the run: the run's own diagnostics stay first, so one pass shows every defect.
        deferred = (
            (
                catalog_diagnostic(
                    AuthoringRuleId.MISSING_EXPECTATION,
                    "The acceptance has no expectation, so Build would check nothing about the generated products.",
                    phase=DiagnosticPhase.EXPECTATION,
                    path=(PROJECT_ACCEPTANCE_PATH.as_posix(), "expectations"),
                    actual=0,
                ),
            )
            if acceptance.products and not acceptance.checks
            else ()
        )

        limit = request.capture_limit(acceptance.declared_rows)
        if acceptance.declared_rows is not None and acceptance.declared_rows > limit:
            return RejectedBuild(
                phase=DiagnosticPhase.POLICY,
                diagnostics=(_row_limit_diagnostic(acceptance.declared_rows, request.max_count),),
                expectations=list_expectations(acceptance, None),
                verification=blocked_verification(verification_options, "The declared rows exceed the Build limit."),
            )
        execution_request = BoundedExecutionRequest(
            xml=xml,
            descriptor_path=PROJECT_ENTRY_PATH,
            max_count=limit,
            smoke_export=verification_options.smoke_export,
            hash_seed=_FIRST_RUN_HASH_SEED,
        )
        return _Preflight(
            request=request,
            acceptance=acceptance,
            document=document,
            steps=step_documents,
            execution=execution_request,
            verification=verification_options,
            files=files,
            diagnostics=diagnostics,
            deferred=deferred,
        )


@dataclass(frozen=True, slots=True)
class BuildDocumentWorkflow:
    _preflight: BuildPreflight
    _executor: BoundedExecutor
    _files: ProjectWorkspace
    _exporters: Callable[[], frozenset[str]]

    def execute(self) -> BuildResult:
        from datamimic_ce.authoring.domain.acceptance_evaluation import (
            evaluate_acceptance,
            evaluate_acceptance_with_results,
            list_expectations,
        )

        checked = self._preflight.check(self._files)
        if isinstance(checked, RejectedBuild):
            return checked
        request = checked.request
        acceptance = checked.acceptance
        document = checked.document
        execution_request = checked.execution
        verification_options = checked.verification
        first = self._executor.execute(execution_request)
        # A failed execution captures nothing; "capture is missing" for each product would only repeat its cause.
        # A failed <assert> keeps the products made before it, and Build names what it could not evaluate.
        failed = (
            not first.stopped_by_assert
            and not first.captured.products
            and any(item.severity == RuleSeverity.ERROR for item in first.diagnostics)
        )
        evaluation = (
            None
            if failed
            else evaluate_acceptance_with_results(acceptance, first.captured, stopped=first.stopped_by_assert)
        )
        expectations = list_expectations(acceptance, None if evaluation is None else evaluation.results)
        diagnostics = (
            *checked.diagnostics,
            *first.diagnostics,
            *(() if evaluation is None else evaluation.diagnostics),
        )
        project_nodes = tuple(
            node for project_document in (document, *checked.steps) for node, _ in iter_dm_json_nodes(project_document)
        )
        targeted = any(node.properties.get("target") for node in project_nodes)
        smoke = smoke_export_evidence(
            verification_options.smoke_export,
            first.smoke_export,
            writes_targets=writes_external_targets(project_nodes, self._exporters()),
        )
        read = [*checked.files, *first.files]
        replay = DeterministicReplayEvidence()
        if verification_options.deterministic_replay:
            if (
                not first.ok
                or not first.base_run_ok
                or any(item.severity == RuleSeverity.ERROR for item in diagnostics)
            ):
                replay = DeterministicReplayEvidence(
                    status=VerificationGateStatus.BLOCKED, reason="The first complete acceptance capture did not pass."
                )
            elif document.root.properties.get("rng_seed") is None:
                replay = unseeded_replay_evidence()
            else:
                for hash_seed in _REPLAY_HASH_SEEDS:
                    second = self._executor.execute(
                        execution_request.model_copy(update={"smoke_export": False, "hash_seed": hash_seed})
                    )
                    read.extend(second.files)
                    replay = replay_evidence(first, second)
                    replay_acceptance = evaluate_acceptance(acceptance, second.captured)
                    if not second.ok or replay_acceptance:
                        replay = replay.model_copy(
                            update={
                                "status": VerificationGateStatus.FAILED,
                                "reason": replay_failure_reason(
                                    second, "The replay did not provide complete passing acceptance evidence"
                                ),
                            }
                        )
                        diagnostics += (*second.diagnostics, *replay_acceptance)
                    if replay.status is VerificationGateStatus.FAILED:
                        break
        if replay.status is VerificationGateStatus.FAILED and not request.verification.deterministic_replay:
            diagnostics += tuple(
                catalog_diagnostic(AuthoringRuleId.VALIDATION, cause.failure_message(), phase=DiagnosticPhase.EVIDENCE)
                for cause in replay_causes(document, checked.steps)
            )
        diagnostics += checked.deferred
        verification = BuildVerificationEvidence(smoke_export=smoke, deterministic_replay=replay)
        if replay.status is VerificationGateStatus.FAILED and evaluation is not None:
            # A check that passed on the first run is not proven when the replay differs.
            expectations = list_expectations(
                acceptance,
                tuple(
                    result if result is ExpectationResult.FAILED else ExpectationResult.NOT_EVALUATED
                    for result in evaluation.results
                ),
            )
        digests: dict[PurePosixPath, str] = {}
        for item in read:
            if digests.setdefault(item.path, item.sha256) != item.sha256:
                diagnostics += (
                    catalog_diagnostic(
                        AuthoringRuleId.VALIDATION,
                        "A project file changed while Build read it; the proof would not bind the bytes that ran.",
                        phase=DiagnosticPhase.EVIDENCE,
                        path=("project", item.path.as_posix()),
                    ),
                )
        artifact = BuildArtifact(
            files=tuple(ProjectFileDigest(path=path, sha256=digests[path]) for path in sorted(digests)),
            **_artifact_provenance(),
        )
        review = ValidatedReviewArtifact.model_validate(artifact.model_dump())
        try:
            products = sample_evidence(first.captured, request.sample_rows)
        except ValueError:
            products = ()
            diagnostics += (
                catalog_diagnostic(
                    AuthoringRuleId.VALIDATION,
                    "The complete capture cannot be represented faithfully.",
                    phase=DiagnosticPhase.EVIDENCE,
                ),
            )
        if (
            not first.ok
            or not first.base_run_ok
            or not products
            or not verification.gates_passed
            or any(item.severity == RuleSeverity.ERROR for item in diagnostics)
        ):
            if not diagnostics or not any(item.severity == RuleSeverity.ERROR for item in diagnostics):
                diagnostics += (
                    catalog_diagnostic(
                        AuthoringRuleId.VALIDATION,
                        "Bounded execution or a requested verification gate failed.",
                        phase=DiagnosticPhase.EVIDENCE,
                    ),
                )
            return RejectedBuild(
                phase=DiagnosticPhase.EVIDENCE,
                diagnostics=_errors_first(diagnostics),
                review_artifact=review,
                evidence=products,
                expectations=expectations,
                verification=verification,
            )
        coverage = build_coverage(
            acceptance,
            seeded=document.root.properties.get("rng_seed") is not None,
            unread_data_files=unread_data_files(
                self._files.list_project_files(),
                (item.path for item in first.files),
                tuple(item.path for item in checked.files),
            ),
        )
        return proven_build(
            artifact=artifact,
            assurance=BuildAssurance(
                mode="target_isolated" if targeted else "local_bounded",
                source_accesses=first.source_accesses,
            ),
            evidence=products,
            coverage=coverage,
            expectations=expectations,
            verification=verification,
            diagnostics=_errors_first((*diagnostics, *coverage.warnings())),
            planned_operations=first.planned_operations,
        )


def _row_limit_diagnostic(declared_rows: int, max_count: int | None) -> Diagnostic:
    """The declared total is a sum of literal counts, so the numbers are Build facts, not descriptor values."""
    ceiling = MAX_AUTHORING_MAX_COUNT
    if max_count is None:
        # A derived limit covers the declared total, so only the ceiling can be too low.
        return catalog_diagnostic(
            AuthoringRuleId.LIMIT,
            f"The products declare {declared_rows} rows in total, above the Build ceiling of {ceiling} rows.",
            phase=DiagnosticPhase.POLICY,
            path=("descriptor", PROJECT_ENTRY_PATH.as_posix()),
            expected=ceiling,
            actual=declared_rows,
            remediation=f"Reduce the counts so that all products together declare at most {ceiling} rows; Build "
            "proves a bounded sample, and datamimic run generates the full volume.",
        )
    above_ceiling = declared_rows > ceiling
    return catalog_diagnostic(
        AuthoringRuleId.LIMIT,
        f"The products declare {declared_rows} rows in total, above max_count {max_count} and above the Build "
        f"ceiling of {ceiling} rows."
        if above_ceiling
        else f"The products declare {declared_rows} rows in total, above max_count {max_count}; max_count limits "
        "the rows of all products together.",
        phase=DiagnosticPhase.POLICY,
        path=(PROJECT_ACCEPTANCE_PATH.as_posix(), "max_count"),
        expected=max_count,
        actual=declared_rows,
        remediation=f"Reduce the counts so that all products together declare at most {ceiling} rows, and set "
        f"max_count to at least that total or remove it; max_count cannot go above {ceiling}."
        if above_ceiling
        else f"Set max_count to at least {declared_rows}, or remove max_count: Build then derives the limit "
        "from the declared counts.",
    )
