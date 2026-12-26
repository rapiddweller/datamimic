# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Proposed project text and static validation evidence."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.common import AuthoringModel, NonEmptyStrictStr
from datamimic_ce.authoring.domain.diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome
from datamimic_ce.authoring.domain.relationships import ModelRelationshipsResult


class CandidateFileEdit(AuthoringModel):
    path: NonEmptyStrictStr
    content: str
    expected_revision: NonEmptyStrictStr | None = None


class CandidateValidationResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal[InspectionOutcome.READY, InspectionOutcome.PARTIAL, InspectionOutcome.REJECTED]
    files_checked: tuple[str, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    relationships: ModelRelationshipsResult | None = None

    @classmethod
    def from_input_error(cls, message: str, path: str = "project") -> CandidateValidationResult:
        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL, path=(path,))
        return cls(outcome=InspectionOutcome.REJECTED, diagnostics=(diagnostic,))


class AppliedFileRevision(AuthoringModel):
    path: NonEmptyStrictStr
    revision: NonEmptyStrictStr


class CandidateWriteFailure(StrEnum):
    CONFLICT = "conflict"
    IO_ERROR = "io_error"


class CandidateApplyResult(AuthoringModel):
    """Disk writes are per file, not atomic: ``partial_failure`` lists the files already replaced."""

    schema_version: Literal["1"] = "1"
    outcome: Literal["applied", "rejected", "partial_failure"]
    files_written: tuple[AppliedFileRevision, ...] = ()
    write_failure: CandidateWriteFailure | None = Field(default=None, exclude=True)
    validation: CandidateValidationResult
    diagnostics: tuple[Diagnostic, ...] = ()
