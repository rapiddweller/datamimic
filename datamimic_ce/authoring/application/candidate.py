# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Check proposed project edits without publishing them or running the model."""

from collections.abc import Sequence
from hashlib import sha256
from pathlib import PurePosixPath

from datamimic_ce.authoring.application.build import BuildDocumentWorkflow
from datamimic_ce.authoring.application.inspection import MAX_INSPECTION_FILES, inspect_model
from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.candidate import (
    AppliedFileRevision,
    CandidateApplyResult,
    CandidateFileEdit,
    CandidateValidationResult,
)
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.include_sites import portable_file
from datamimic_ce.authoring.domain.model_facts import InspectionScope
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome
from datamimic_ce.authoring.domain.requests import RejectedBuild, validate_editable_project_path
from datamimic_ce.authoring.ports import ProjectFiles
from datamimic_ce.authoring.projection.relationships import model_relationships


class _OverlayProjectFiles:
    def __init__(self, base: ProjectFiles, proposed: dict[PurePosixPath, bytes]) -> None:
        self._base = base
        self._proposed = proposed

    def _read(self, path: PurePosixPath, limit: int | None) -> bytes:
        data = self._proposed[path]
        if limit is not None and len(data) > limit:
            raise ValueError("Candidate file exceeds the read limit.")
        return data

    def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
        if path in self._proposed:
            return self._read(path, max_bytes)
        return self._base.read_project_file(path, max_bytes=max_bytes)

    def read_contained_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes:
        if path in self._proposed:
            return self._read(path, max_bytes)
        return self._base.read_contained_project_file(path, max_bytes=max_bytes)

    def read_editable_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes:
        if path in self._proposed:
            return self._read(path, max_bytes)
        return self._base.read_editable_project_file(path, max_bytes=max_bytes)

    def list_project_files(self) -> tuple[PurePosixPath, ...]:
        return tuple(sorted(self._proposed.keys() | set(self._base.list_project_files())))

    def create_editable_project_file(self, path: PurePosixPath, content: bytes, *, max_bytes: int) -> None:
        raise PermissionError("Candidate validation is read-only.")

    def replace_editable_project_file(
        self, path: PurePosixPath, previous: bytes, updated: bytes, *, max_bytes: int
    ) -> bool:
        raise PermissionError("Candidate validation is read-only.")


def _reject(message: str, path: str) -> CandidateValidationResult:
    diagnostic = catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL, path=(path,))
    return CandidateValidationResult(outcome=InspectionOutcome.REJECTED, diagnostics=(diagnostic,))


def validate_candidate(
    files: ProjectFiles,
    build: BuildDocumentWorkflow,
    edits: Sequence[CandidateFileEdit],
    exporters: frozenset[str],
    scope: InspectionScope,
) -> CandidateValidationResult:
    if len(edits) > MAX_INSPECTION_FILES + 1:
        return _reject("Too many candidate files for static inspection.", "edits")
    proposed: dict[PurePosixPath, bytes] = {}
    for edit in edits:
        try:
            path = validate_editable_project_path(PurePosixPath(edit.path))
            if not portable_file(path) or path.as_posix() != edit.path:
                return _reject("Use a portable project-relative POSIX path.", edit.path)
            if path in proposed:
                return _reject("Duplicate candidate path.", edit.path)
            if len(edit.content) > MAX_AUTHORING_XML_LENGTH:
                return _reject("Candidate file exceeds the size limit.", edit.path)
            data = edit.content.encode("utf-8")
            if len(data) > MAX_AUTHORING_XML_LENGTH:
                return _reject("Candidate file exceeds the size limit.", edit.path)
            # The lexical reader rejects symlinks even when no revision was supplied.
            try:
                current = files.read_editable_project_file(path, max_bytes=MAX_AUTHORING_XML_LENGTH)
            except FileNotFoundError:
                current = None
            if edit.expected_revision is not None and (
                current is None or sha256(current).hexdigest() != edit.expected_revision
            ):
                return _reject("Stale revision. Read the current file again.", edit.path)
            proposed[path] = data
        except (OSError, ValueError):
            return _reject("Use a contained UTF-8 XML descriptor or acceptance/build.json.", edit.path)

    overlay = _OverlayProjectFiles(files, proposed)
    checked = build.preflight(overlay)
    if isinstance(checked, RejectedBuild):
        return CandidateValidationResult(outcome=InspectionOutcome.REJECTED, diagnostics=checked.diagnostics)
    paths = tuple(dict.fromkeys(item.path for item in checked.files))
    for path in proposed:
        if path not in paths:
            return _reject("The project does not include this candidate file.", path.as_posix())
    relationships = model_relationships(
        inspect_model(overlay, exporters, scope), product=scope.product, identify=scope.identify
    )
    return CandidateValidationResult(
        outcome=InspectionOutcome.REJECTED if checked.deferred else relationships.outcome,
        files_checked=tuple(path.as_posix() for path in paths),
        diagnostics=(*checked.deferred, *checked.diagnostics),
        relationships=relationships,
    )


def _write_failure(message: str, path: str) -> Diagnostic:
    return catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL, path=(path,))


def apply_candidate(
    files: ProjectFiles,
    build: BuildDocumentWorkflow,
    edits: Sequence[CandidateFileEdit],
    exporters: frozenset[str],
    scope: InspectionScope,
) -> CandidateApplyResult:
    for edit in edits:
        if edit.expected_revision is None:
            validation = _reject("Every applied edit needs an expected_revision.", edit.path)
            return CandidateApplyResult(outcome="rejected", validation=validation)
    validation = validate_candidate(files, build, edits, exporters, scope)
    if validation.outcome != InspectionOutcome.READY:
        return CandidateApplyResult(outcome="rejected", validation=validation)
    written: list[AppliedFileRevision] = []
    for edit in edits:
        updated = edit.content.encode("utf-8")
        try:
            path = PurePosixPath(edit.path)
            previous = files.read_editable_project_file(path, max_bytes=MAX_AUTHORING_XML_LENGTH)
            changed = sha256(previous).hexdigest() == edit.expected_revision and files.replace_editable_project_file(
                path, previous, updated, max_bytes=MAX_AUTHORING_XML_LENGTH
            )
            message = "The file changed after validation. Read it again."
        except (OSError, ValueError):
            changed = False
            message = "The file could not be replaced in the POSIX workspace."
        if not changed:
            return CandidateApplyResult(
                outcome="partial_failure" if written else "rejected",
                files_written=tuple(written),
                validation=validation,
                diagnostics=(_write_failure(message, edit.path),),
            )
        written.append(AppliedFileRevision(path=edit.path, revision=sha256(updated).hexdigest()))
    return CandidateApplyResult(outcome="applied", files_written=tuple(written), validation=validation)
