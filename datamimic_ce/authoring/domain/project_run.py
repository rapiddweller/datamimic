# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Request and result of running a project for its real output."""

from __future__ import annotations

import keyword
import os
from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StrictBool, StrictInt, StrictStr, model_validator

from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat

from .build_rules import catalog_diagnostic
from .common import AuthoringModel, NonEmptyStrictStr, NonNegativeStrictInt
from .coverage import BuildCoverage
from .diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from .requests import BuildArtifact, BuildOutcome, RejectedBuild

MAX_PROJECT_RUN_SECONDS = 840
MAX_LISTED_ARTIFACTS = 200
LOG_TAIL_LINES = 50
INVALID_PROPERTY_NAME = "requires a valid Python property name"
INLINE_SCRIPT = "inline"
RECORD_FOLDER = PurePosixPath("docs/runs")
_NON_PORTABLE = frozenset("\\:")


def recorded_csv_paths(record: str, artifact: str) -> tuple[PurePosixPath, PurePosixPath]:
    """Validate both project paths before the first read."""
    folder = PurePosixPath(record)
    output = PurePosixPath(artifact)
    if (
        folder.parent != RECORD_FOLDER
        or len(output.parts) < 3
        or not output.is_relative_to("output")
        or any(os.pardir in path.parts or not _NON_PORTABLE.isdisjoint(path.as_posix()) for path in (folder, output))
        or SourceFileFormat(output.suffix.lower()) is not SourceFileFormat.CSV
    ):
        raise ValueError("Invalid run record or CSV path")
    return folder, output


class ProjectRunOutcome(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    TIMEOUT = "timeout"
    NOT_RUN = "not_run"


def run_outcome(
    exit_code: int | None,
) -> Literal[ProjectRunOutcome.COMPLETED, ProjectRunOutcome.FAILED, ProjectRunOutcome.TIMEOUT]:
    """The one outcome rule: no exit code means the run was stopped at its timeout."""
    if exit_code is None:
        return ProjectRunOutcome.TIMEOUT
    return ProjectRunOutcome.COMPLETED if exit_code == 0 else ProjectRunOutcome.FAILED


class NotRunReason(StrEnum):
    INPUT = "input"
    BUILD_REJECTED = "build_rejected"
    SIDE_EFFECTS_NOT_ALLOWED = "side_effects_not_allowed"
    CONFIRMATION_REQUIRED = "confirmation_required"


class ExternalEffectKind(StrEnum):
    DATABASE = "database"
    MONGODB = "mongodb"
    EXECUTE = "execute"
    # A createTable generate: the run creates the table client.entity when it is missing.
    SCHEMA = "schema"
    TARGET = "target"
    UNRESOLVED = "unresolved"


class ExternalEffect(AuthoringModel):
    """One statement of the project that reaches outside the project directory."""

    kind: ExternalEffectKind
    name: NonEmptyStrictStr
    descriptor: NonEmptyStrictStr
    declared_read_only: StrictBool | None = Field(
        default=None,
        description="Database client setting in the resolved model. This does not attest server permissions.",
    )


class ProjectArtifact(AuthoringModel):
    path: NonEmptyStrictStr
    bytes: NonNegativeStrictInt
    sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")] | None = Field(
        default=None, description="Digest of the file after the run; absent when the file could not be read."
    )


def _is_property_name(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name)


def _checked_property_name(name: str) -> str:
    if not _is_property_name(name):
        raise ValueError(INVALID_PROPERTY_NAME)
    return name


class ProjectParam(AuthoringModel):
    """One runtime property NAME=VALUE handed to the run."""

    name: Annotated[StrictStr, AfterValidator(_checked_property_name)]
    value: StrictStr

    @classmethod
    def parse(cls, entry: str, value_label: str = "VALUE") -> ProjectParam:
        """The one owner of the NAME=VALUE syntax and the property-name rule of `--param` and `--param-env`.

        The first '=' separates; the value may hold more of them or be empty. The name is a Python identifier that is
        not a keyword, because scripts read it as a bare name. The caller prefixes the option it reports.
        """
        name, separator, value = entry.partition("=")
        if not separator:
            raise ValueError(f"requires NAME={value_label}")
        if not _is_property_name(name):
            raise ValueError(INVALID_PROPERTY_NAME)
        return cls(name=name, value=value)


class ProjectRunRequest(AuthoringModel):
    allow_side_effects: StrictBool = False
    params: tuple[ProjectParam, ...] = ()
    timeout_seconds: Annotated[StrictInt, Field(ge=1, le=MAX_PROJECT_RUN_SECONDS)] = 600

    @model_validator(mode="after")
    def unique_param_names(self) -> ProjectRunRequest:
        seen: set[str] = set()
        for param in self.params:
            if param.name in seen:
                raise ValueError(f"Duplicate runtime property: {param.name}")
            seen.add(param.name)
        return self


ProjectRunBuild = Annotated[
    RejectedBuild | BuildArtifact | None,
    Field(description="The Build artifact, or the full rejection if Build did not pass."),
]


# Spelled out in both results: ArchKeel decides an inline Literal, not an alias, as an API type.
# A test holds the two enums equal.
_NOT_RUN_REASON_DESCRIPTION = (
    "Why nothing ran: input (invalid project or options), build_rejected, side_effects_not_allowed, "
    "or confirmation_required (an unverified run that was not confirmed); null after a run."
)


class ProjectRunResult(AuthoringModel):
    outcome: Literal[
        ProjectRunOutcome.COMPLETED, ProjectRunOutcome.FAILED, ProjectRunOutcome.TIMEOUT, ProjectRunOutcome.NOT_RUN
    ]
    not_run_reason: (
        Literal[
            NotRunReason.INPUT,
            NotRunReason.BUILD_REJECTED,
            NotRunReason.SIDE_EFFECTS_NOT_ALLOWED,
            NotRunReason.CONFIRMATION_REQUIRED,
        ]
        | None
    ) = Field(default=None, description=_NOT_RUN_REASON_DESCRIPTION)
    build: ProjectRunBuild = None
    build_outcome: Literal[BuildOutcome.READY, BuildOutcome.READY_WITH_GAPS] | None = Field(
        default=None, description="The outcome of the Build that preceded the run; absent when Build rejected."
    )
    coverage: BuildCoverage | None = Field(
        default=None, description="What that Build did not check. Fix each open gap before you report success."
    )
    action_required: str | None = Field(
        default=None, description="Set when the Build had open coverage gaps; do not report success until fixed."
    )
    build_file_mismatches: tuple[NonEmptyStrictStr, ...] | None = Field(
        default=None,
        description="Build paths missing, unreadable or with different digests before or after execution. "
        "Empty means all digests matched at both checks; null means no comparison.",
    )
    required_side_effects: tuple[ExternalEffect, ...] = ()
    exit_code: StrictInt | None = None
    duration_seconds: float | None = Field(default=None, ge=0)
    artifacts: tuple[ProjectArtifact, ...] = ()
    artifact_count: NonNegativeStrictInt = 0
    log_tail: tuple[StrictStr, ...] = ()
    record_path: NonEmptyStrictStr | None = Field(
        default=None,
        description="Project-relative folder with run.json and the full run.log; absent when it could not be written.",
    )
    diagnostics: tuple[Diagnostic, ...] = ()

    @model_validator(mode="after")
    def consistent_outcome(self) -> ProjectRunResult:
        has_execution = any(
            (
                self.exit_code is not None,
                self.duration_seconds is not None,
                bool(self.artifacts),
                self.artifact_count != 0,
                bool(self.log_tail),
                self.build_file_mismatches is not None,
            )
        )
        if self.outcome == ProjectRunOutcome.NOT_RUN:
            if self.not_run_reason == NotRunReason.INPUT:
                valid = (
                    self.build is None
                    and self.build_outcome is None
                    and self.coverage is None
                    and not self.required_side_effects
                    and not has_execution
                )
            elif self.not_run_reason == NotRunReason.BUILD_REJECTED:
                valid = (
                    isinstance(self.build, RejectedBuild)
                    and self.build_outcome is None
                    and self.coverage is None
                    and not self.required_side_effects
                    and not has_execution
                )
            else:
                valid = (
                    self.not_run_reason == NotRunReason.SIDE_EFFECTS_NOT_ALLOWED
                    and isinstance(self.build, BuildArtifact)
                    and self.build_outcome is not None
                    and self.coverage is not None
                    and bool(self.required_side_effects)
                    and not has_execution
                )
        else:
            valid = (
                self.not_run_reason is None
                and isinstance(self.build, BuildArtifact)
                and self.build_outcome is not None
                and self.build_file_mismatches is not None
                and self.coverage is not None
                and not self.required_side_effects
                and self.duration_seconds is not None
                and self.outcome == run_outcome(self.exit_code)
            )
        if (self.action_required is not None) != (self.build_outcome == BuildOutcome.READY_WITH_GAPS):
            valid = False
        if not valid:
            raise ValueError("Project run outcome contradicts its execution and Build fields")
        return self

    @classmethod
    def from_input_error(cls, message: str) -> ProjectRunResult:
        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL)
        return ProjectRunResult(
            outcome=ProjectRunOutcome.NOT_RUN, not_run_reason=NotRunReason.INPUT, diagnostics=(diagnostic,)
        )


class ProjectRunExecution(AuthoringModel):
    """What the child process did, before the workflow names its outcome."""

    exit_code: StrictInt | None
    timed_out: StrictBool
    duration_seconds: float = Field(ge=0)
    artifacts: tuple[ProjectArtifact, ...]
    artifact_count: NonNegativeStrictInt
    log_tail: tuple[StrictStr, ...]
    record_path: NonEmptyStrictStr | None = None
    build_file_mismatches: tuple[NonEmptyStrictStr, ...] | None = None

    @model_validator(mode="after")
    def timeout_has_no_exit_code(self) -> ProjectRunExecution:
        if self.timed_out != (self.exit_code is None):
            raise ValueError("A run timed out exactly when it has no exit code")
        return self

    @property
    def outcome(self) -> Literal[ProjectRunOutcome.COMPLETED, ProjectRunOutcome.FAILED, ProjectRunOutcome.TIMEOUT]:
        return run_outcome(self.exit_code)


class ProjectRunRecord(AuthoringModel):
    """The audit record of one run (docs/runs/<start>_<task id>/run.json). docs/ is no Build input."""

    schema_version: Literal["1"] = "1"
    task_id: NonEmptyStrictStr
    actor: StrictStr | None
    started_utc: NonEmptyStrictStr
    ended_utc: NonEmptyStrictStr
    ce_version: NonEmptyStrictStr
    python_version: NonEmptyStrictStr
    commit: NonEmptyStrictStr | None = Field(
        default=None, description="The source commit of the engine that ran; null when the install names none."
    )
    param_names: tuple[StrictStr, ...] = Field(description="The names only: a value can be a secret.")
    proof: BuildArtifact | None = Field(description="The Build proof the run used; absent in an unverified run.")
    build_outcome: Literal[BuildOutcome.READY, BuildOutcome.READY_WITH_GAPS] | None = None
    build_file_mismatches: tuple[NonEmptyStrictStr, ...] | None = None
    outcome: Literal[ProjectRunOutcome.COMPLETED, ProjectRunOutcome.FAILED, ProjectRunOutcome.TIMEOUT]
    exit_code: StrictInt | None
    duration_seconds: float = Field(ge=0)
    outputs: tuple[ProjectArtifact, ...]
    output_count: NonNegativeStrictInt
    log: NonEmptyStrictStr = Field(description="The full log, relative to the record folder.")


class UnverifiedProjectRunResult(AuthoringModel):
    verification: Literal["not_verified"] = "not_verified"
    outcome: Literal[
        ProjectRunOutcome.NOT_RUN, ProjectRunOutcome.COMPLETED, ProjectRunOutcome.FAILED, ProjectRunOutcome.TIMEOUT
    ]
    not_run_reason: (
        Literal[
            NotRunReason.INPUT,
            NotRunReason.BUILD_REJECTED,
            NotRunReason.SIDE_EFFECTS_NOT_ALLOWED,
            NotRunReason.CONFIRMATION_REQUIRED,
        ]
        | None
    ) = Field(default=None, description=_NOT_RUN_REASON_DESCRIPTION)
    message: StrictStr
    execution: ProjectRunExecution | None = None
    details_truncated: StrictBool = False

    @model_validator(mode="after")
    def consistent_execution(self) -> UnverifiedProjectRunResult:
        if self.outcome == ProjectRunOutcome.NOT_RUN:
            # Build never runs here, so a rejected Build is no cause of this result.
            valid = self.execution is None and self.not_run_reason in (
                NotRunReason.INPUT,
                NotRunReason.CONFIRMATION_REQUIRED,
                NotRunReason.SIDE_EFFECTS_NOT_ALLOWED,
            )
        else:
            valid = (
                self.not_run_reason is None and self.execution is not None and self.execution.outcome == self.outcome
            )
        if not valid:
            raise ValueError("Unverified run outcome contradicts its execution")
        return self

    @classmethod
    def from_input_error(cls, message: str) -> UnverifiedProjectRunResult:
        return UnverifiedProjectRunResult(
            outcome=ProjectRunOutcome.NOT_RUN, not_run_reason=NotRunReason.INPUT, message=message
        )
