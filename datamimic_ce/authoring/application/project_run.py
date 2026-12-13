# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Run projects and verify saved outputs against their run records."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from pathlib import PurePosixPath
from typing import Literal

from datamimic_ce.authoring.application.use_cases import source_commit as installed_source_commit
from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringRuleId,
    AuthoringSystemDiagnosticCode,
    Diagnostic,
    DiagnosticPhase,
)
from datamimic_ce.authoring.domain.project_run import (
    ExternalEffect,
    ExternalEffectKind,
    NotRunReason,
    ProjectRunOutcome,
    ProjectRunRecord,
    ProjectRunRequest,
    ProjectRunResult,
    UnverifiedProjectRunResult,
)
from datamimic_ce.authoring.domain.requests import (
    BuildOutcome,
    BuildResult,
    ExcerptOutcome,
    ProjectOutputExcerpt,
    ReadyBuild,
    ReadyWithGapsBuild,
    valid_excerpt_range,
)
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.ports import ExternalEffectsDetector, ProjectFiles, ProjectRunner


def _refusal_message(effects: tuple[ExternalEffect, ...]) -> str:
    """Name the files that run Python code: a hybrid project with one lib file is refused for that file alone."""
    scripts = sorted({effect.name for effect in effects if effect.kind is ExternalEffectKind.EXECUTE})
    parts: list[str] = []
    if scripts:
        # Operators only: a method call here would raise ArchKeel's unresolved-call count.
        inside = all(
            script != "inline" and script[:1] not in ("/", "\\") and ":" not in script and ".." not in script
            for script in scripts
        )
        parts.append(f"runs Python code from {', '.join(scripts)}" + (" (inside the project)" if inside else ""))
    if any(effect.kind is not ExternalEffectKind.EXECUTE for effect in effects):
        parts.append("reaches outside its directory")
    return f"The project {' and '.join(parts)}; nothing was run."


def _refusal_remediation(effects: tuple[ExternalEffect, ...]) -> str:
    """Name each effect of required_side_effects and the exact option that permits them, in the same order."""
    listed = "; ".join(
        f"run Python code from {effect.name}"
        if effect.kind is ExternalEffectKind.EXECUTE
        else f"{effect.kind.value} {effect.name} (declared in {effect.descriptor})"
        for effect in effects
    )
    return (
        f"Confirm with the user that this run may: {listed}. Then run again with --allow-side-effects (CLI) or "
        "allow_side_effects true (MCP). The option permits exactly the effects in required_side_effects: the "
        "project's own Python files and the statements that reach outside the project directory. Files below "
        "output/ need no option."
    )


class ProjectRunWorkflow:
    def __init__(
        self, build: Callable[[], BuildResult], effects: ExternalEffectsDetector, runner: ProjectRunner
    ) -> None:
        self._build = build
        self._effects = effects
        self._runner = runner

    def execute_unverified(self, request: ProjectRunRequest, confirm_unverified: bool) -> UnverifiedProjectRunResult:
        if confirm_unverified is not True or not request.allow_side_effects:
            return UnverifiedProjectRunResult(
                outcome=ProjectRunOutcome.NOT_RUN,
                not_run_reason=NotRunReason.CONFIRMATION_REQUIRED
                if confirm_unverified is not True
                else NotRunReason.SIDE_EFFECTS_NOT_ALLOWED,
                message="Confirm the unverified run and allow side effects; nothing was run.",
            )
        execution = self._runner.run(request.params, request.timeout_seconds, source_commit=installed_source_commit())
        outcome = execution.outcome
        message = "Build was not run. Execution does not verify the project or its effects."
        if outcome != ProjectRunOutcome.COMPLETED:
            message += " Effects may have partially persisted. Inspect the target state independently before retrying."
        if execution.record_path is None:
            message += " No run record was written below docs/runs/ of the project."
        return UnverifiedProjectRunResult(
            outcome=outcome,
            message=message,
            execution=execution,
        )

    def execute(self, request: ProjectRunRequest) -> ProjectRunResult:
        build = self._build()
        if not isinstance(build, (ReadyBuild, ReadyWithGapsBuild)):
            return ProjectRunResult(
                outcome=ProjectRunOutcome.NOT_RUN, not_run_reason=NotRunReason.BUILD_REJECTED, build=build
            )
        outcome_name: Literal[BuildOutcome.READY, BuildOutcome.READY_WITH_GAPS] = build.outcome
        action_required = build.action_required if isinstance(build, ReadyWithGapsBuild) else None
        effects = self._effects.effects()
        if effects and not request.allow_side_effects:
            return ProjectRunResult(
                outcome=ProjectRunOutcome.NOT_RUN,
                not_run_reason=NotRunReason.SIDE_EFFECTS_NOT_ALLOWED,
                build=build.artifact,
                build_outcome=outcome_name,
                coverage=build.coverage,
                action_required=action_required,
                required_side_effects=effects,
                diagnostics=(
                    catalog_diagnostic(
                        AuthoringRuleId.SIDE_EFFECT,
                        _refusal_message(effects),
                        phase=DiagnosticPhase.POLICY,
                        remediation=_refusal_remediation(effects),
                    ),
                    *tuple(item for item in build.diagnostics if item.severity == RuleSeverity.WARNING),
                ),
            )
        execution = self._runner.run(
            request.params,
            request.timeout_seconds,
            build.artifact,
            build_outcome=outcome_name,
            source_commit=installed_source_commit(),
        )
        outcome = execution.outcome
        diagnostics: tuple[Diagnostic, ...] = tuple(
            item for item in build.diagnostics if item.severity == RuleSeverity.WARNING
        )
        if outcome != ProjectRunOutcome.COMPLETED:
            diagnostics += (
                Diagnostic(
                    code=AuthoringSystemDiagnosticCode.CHILD_EXECUTION,
                    phase=DiagnosticPhase.EVIDENCE,
                    message="The project run timed out."
                    if outcome == ProjectRunOutcome.TIMEOUT
                    else "The project run failed.",
                    remediation="Read log_tail, repair the project, then run Build again.",
                ),
            )
        if execution.record_path is None:
            diagnostics += (
                Diagnostic(
                    code=AuthoringSystemDiagnosticCode.ENVIRONMENT,
                    phase=DiagnosticPhase.EVIDENCE,
                    severity="warning",
                    message="The run record could not be written below docs/runs/ of the project.",
                    remediation="Make docs/ writable inside the project; this run has no record or full log on disk.",
                ),
            )
        return ProjectRunResult(
            outcome=outcome,
            exit_code=execution.exit_code,
            duration_seconds=execution.duration_seconds,
            build=build.artifact,
            build_outcome=outcome_name,
            build_file_mismatches=execution.build_file_mismatches,
            coverage=build.coverage,
            action_required=action_required,
            artifacts=execution.artifacts,
            artifact_count=execution.artifact_count,
            log_tail=execution.log_tail,
            record_path=execution.record_path,
            diagnostics=diagnostics,
        )


def read_run_output(
    files: ProjectFiles, record_path: str, artifact_path: str, *, offset: int, limit: int
) -> ProjectOutputExcerpt:
    rejected = ProjectOutputExcerpt(
        outcome=ExcerptOutcome.REJECTED, message="The recorded CSV is unavailable or changed."
    )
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
            or not valid_excerpt_range(offset=offset, limit=limit)
        ):
            return rejected
        raw_record = files.read_contained_project_file(record_folder / "run.json", max_bytes=MAX_AUTHORING_XML_LENGTH)
        record = ProjectRunRecord.model_validate_json(raw_record)
        if (
            record.outcome != ProjectRunOutcome.COMPLETED
            or record.exit_code != 0
            or not record_folder.name.endswith(f"_{record.task_id}")
        ):
            return rejected
        artifact_name = artifact.as_posix()
        matches = [item for item in record.outputs if item.path == artifact_name]
        if len(matches) != 1 or matches[0].sha256 is None:
            return rejected
        raw = files.read_contained_project_file(artifact, max_bytes=MAX_AUTHORING_XML_LENGTH)
        if len(raw) != matches[0].bytes or sha256(raw).hexdigest() != matches[0].sha256:
            return rejected
        csv_text = raw.decode("utf-8")
        if offset > len(csv_text):
            return rejected
    except (OSError, ValueError):
        return rejected
    end = offset + limit
    return ProjectOutputExcerpt(
        outcome=ExcerptOutcome.READ,
        record_path=record_folder.as_posix(),
        artifact_path=artifact_name,
        artifact_sha256=matches[0].sha256,
        text=csv_text[offset:end],
        offset=offset,
        next_offset=end if end < len(csv_text) else None,
    )
