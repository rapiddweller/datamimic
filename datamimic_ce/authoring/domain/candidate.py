# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Proposed project text and static validation evidence."""

from typing import Literal

from datamimic_ce.authoring.domain.common import AuthoringModel, NonEmptyStrictStr
from datamimic_ce.authoring.domain.diagnostics import Diagnostic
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


class AppliedFileRevision(AuthoringModel):
    path: NonEmptyStrictStr
    revision: NonEmptyStrictStr


class CandidateApplyResult(AuthoringModel):
    """Disk writes are per file, not atomic: ``partial_failure`` lists the files already replaced."""

    schema_version: Literal["1"] = "1"
    outcome: Literal["applied", "rejected", "partial_failure"]
    files_written: tuple[AppliedFileRevision, ...] = ()
    validation: CandidateValidationResult
    diagnostics: tuple[Diagnostic, ...] = ()
