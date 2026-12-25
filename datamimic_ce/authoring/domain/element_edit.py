# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Typed request and result contracts for surgical single-element XML edits."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, StrictBool

from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.candidate import CandidateValidationResult
from datamimic_ce.authoring.domain.common import AuthoringModel, NonEmptyStrictStr, PositiveStrictInt
from datamimic_ce.authoring.domain.diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.requests import DescriptorRevision


class ElementEditOutcome(StrEnum):
    DRY_RUN = "dry_run"
    APPLIED = "applied"
    REJECTED = "rejected"
    CONFLICT = "conflict"


class ElementEditRequest(AuthoringModel):
    """Identify one XML opening tag by path, line, tag and optional name attribute."""

    file: NonEmptyStrictStr
    expected_revision: DescriptorRevision
    line: PositiveStrictInt
    tag: NonEmptyStrictStr
    name: NonEmptyStrictStr | None = None
    set_attributes: dict[str, str] = Field(default_factory=dict)
    remove_attributes: tuple[str, ...] = ()
    dry_run: StrictBool = False


class ElementEditResult(AuthoringModel):
    schema_version: Literal["1"] = "1"
    outcome: Literal[
        ElementEditOutcome.DRY_RUN,
        ElementEditOutcome.APPLIED,
        ElementEditOutcome.REJECTED,
        ElementEditOutcome.CONFLICT,
    ]
    file: str
    previous_revision: DescriptorRevision | None = None
    new_revision: DescriptorRevision | None = None
    diff: str = ""
    dry_run: StrictBool = False
    validation: CandidateValidationResult | None = None
    diagnostics: tuple[Diagnostic, ...] = ()

    @classmethod
    def from_input_error(cls, message: str, file: str, *, dry_run: bool = False) -> ElementEditResult:
        diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL, path=(file,))
        return cls(outcome=ElementEditOutcome.REJECTED, file=file, dry_run=dry_run, diagnostics=(diagnostic,))
