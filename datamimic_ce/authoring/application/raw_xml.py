# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Validate and execute raw XML through the same bounded CE adapter."""

from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringRuleId,
    AuthoringSystemDiagnosticCode,
    Diagnostic,
    DiagnosticPhase,
)
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest, RunPhase, RunRequest, RunResult
from datamimic_ce.authoring.ports import BoundedExecutor, DescriptorValidator
from datamimic_ce.authoring.projection.evidence import sample_evidence
from datamimic_ce.errors.codes import IssueCode


class RawXmlUseCase:
    def __init__(self, validator: DescriptorValidator, executor: BoundedExecutor) -> None:
        self._validator = validator
        self._executor = executor

    def execute(self, request: RunRequest, *, phase: RunPhase) -> RunResult:
        lint = self._validator.validate(request.xml, descriptor_path=request.descriptor_path)
        if not lint.ok:
            return RunResult(ok=False, phase=RunPhase.LINT, diagnostics=lint.diagnostics)
        if phase is RunPhase.DRY_RUN and request.allow_side_effects:
            return RunResult(
                ok=False,
                phase=phase,
                diagnostics=(
                    catalog_diagnostic(
                        AuthoringRuleId.SIDE_EFFECT,
                        "Dry-run cannot enable side effects.",
                        phase=DiagnosticPhase.POLICY,
                    ),
                ),
            )
        if len(request.xml) > MAX_AUTHORING_XML_LENGTH:
            return RunResult(
                ok=False,
                phase=phase,
                diagnostics=(
                    catalog_diagnostic(
                        AuthoringRuleId.LIMIT,
                        "Descriptor exceeds the bounded XML size limit.",
                        phase=DiagnosticPhase.POLICY,
                        path=("xml",),
                        expected=MAX_AUTHORING_XML_LENGTH,
                        actual=len(request.xml),
                    ),
                ),
            )
        evidence = self._executor.execute(
            BoundedExecutionRequest(
                xml=request.xml,
                descriptor_path=request.descriptor_path,
                max_count=request.max_count,
                allow_side_effects=request.allow_side_effects,
                timeout_seconds=request.timeout_seconds,
            )
        )
        try:
            products = sample_evidence(evidence.captured, request.sample_rows)
        except ValueError:
            return RunResult(
                ok=False,
                phase=phase,
                diagnostics=(
                    *evidence.diagnostics,
                    catalog_diagnostic(
                        AuthoringRuleId.VALIDATION,
                        "Bounded capture cannot be represented faithfully.",
                        phase=DiagnosticPhase.EVIDENCE,
                    ),
                ),
            )
        # Lint warnings stay out of dry-run by design; #694 needs this one located, file-derived warning in both
        # channels. Keep the change narrow so an unseeded descriptor does not suddenly report DM303 during a run.
        separator_warnings = tuple(
            item
            for item in lint.diagnostics
            if item.code == IssueCode.SOURCE_INVALID_CSV and item.severity == "warning"
        )
        diagnostics = (*separator_warnings, *evidence.diagnostics)
        if phase is RunPhase.RUN and request.allow_side_effects:
            # The run writes into a private copy of the project that is deleted afterwards: ok must not read as "the
            # files exist".
            diagnostics = (
                *diagnostics,
                Diagnostic(
                    code=AuthoringSystemDiagnosticCode.ENVIRONMENT,
                    phase=DiagnosticPhase.EVIDENCE,
                    severity="warning",
                    message=(
                        "Files that this run writes stay in a private copy that is deleted afterwards; database and "
                        "MongoDB targets are written."
                    ),
                    remediation="Use run-project to keep the files of a project.",
                ),
            )
        return RunResult(
            ok=evidence.ok and evidence.base_run_ok, phase=phase, products=products, diagnostics=diagnostics
        )
