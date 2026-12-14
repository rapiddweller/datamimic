# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Read, lint and safely edit the descriptor bound to an Authoring application."""

from __future__ import annotations

import re
from hashlib import sha256
from itertools import islice
from pathlib import PurePosixPath

from pydantic import ValidationError

from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.requests import (
    PROJECT_ACCEPTANCE_PATH,
    PROJECT_ENTRY_PATH,
    BuildRequestV5,
    DescriptorEditRequest,
    DescriptorEditResult,
    DescriptorExcerpt,
    EditOutcome,
    ExcerptOutcome,
    LintRequest,
    LintResult,
    RejectedBuild,
    valid_excerpt_range,
)
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.ports import DescriptorValidator, ProjectFiles


class DescriptorWorkflow:
    def __init__(self, files: ProjectFiles, path: PurePosixPath, validator: DescriptorValidator) -> None:
        self._files = files
        self._path = path
        self._validator = validator

    def _read_editable(self) -> bytes:
        return self._files.read_editable_project_file(self._path, max_bytes=MAX_AUTHORING_XML_LENGTH)

    def excerpt(self, *, start_line: int, offset: int | None, limit: int) -> DescriptorExcerpt:
        if not valid_excerpt_range(start_line=start_line, offset=0 if offset is None else offset, limit=limit):
            return DescriptorExcerpt(
                outcome=ExcerptOutcome.REJECTED,
                message="Use a positive line, a nonnegative offset and a valid excerpt length.",
            )
        try:
            raw = self._read_editable()
            xml = raw.decode("utf-8")
        except (OSError, ValueError):
            return DescriptorExcerpt(
                outcome=ExcerptOutcome.REJECTED, message="Use a readable XML descriptor or acceptance/build.json."
            )
        if offset is None:
            offset = 0
            if start_line > 1:
                newline = None
                if start_line <= len(xml) + 1:
                    newline = next(islice(re.finditer(r"\r\n|\r|\n", xml), start_line - 2, None), None)
                if newline is None:
                    return DescriptorExcerpt(
                        outcome=ExcerptOutcome.REJECTED, message="The requested line is outside the file."
                    )
                offset = newline.end()
        if offset > len(xml):
            return DescriptorExcerpt(
                outcome=ExcerptOutcome.REJECTED, message="The requested offset is outside the file."
            )
        end = offset + limit
        return DescriptorExcerpt(
            outcome=ExcerptOutcome.READ,
            descriptor_path=self._path,
            revision=sha256(raw).hexdigest(),
            text=xml[offset:end],
            offset=offset,
            next_offset=end if end < len(xml) else None,
        )

    def create(self, text: str) -> DescriptorEditResult:
        if self._path.suffix.lower() != PROJECT_ENTRY_PATH.suffix:
            return DescriptorEditResult(outcome=EditOutcome.REJECTED, message="Creation accepts XML descriptors only.")
        content = text.encode("utf-8")
        if len(content) > MAX_AUTHORING_XML_LENGTH:
            return DescriptorEditResult(outcome=EditOutcome.REJECTED, message="The descriptor exceeds the size limit.")
        validation = self._validator.validate(text)
        if not validation.ok:
            return DescriptorEditResult(outcome=EditOutcome.REJECTED, diagnostics=validation.diagnostics)
        try:
            self._files.create_editable_project_file(self._path, content, max_bytes=MAX_AUTHORING_XML_LENGTH)
        except FileExistsError:
            return DescriptorEditResult(outcome=EditOutcome.CONFLICT, message="The descriptor already exists.")
        except (OSError, ValueError):
            return DescriptorEditResult(
                outcome=EditOutcome.REJECTED, message="The descriptor could not be created in the POSIX workspace."
            )
        return DescriptorEditResult(
            outcome=EditOutcome.CREATED, descriptor_path=self._path, revision=sha256(content).hexdigest()
        )

    def edit(self, request: DescriptorEditRequest) -> DescriptorEditResult:
        try:
            raw = self._read_editable()
            xml = raw.decode("utf-8")
            if sha256(raw).hexdigest() != request.revision:
                return DescriptorEditResult(
                    outcome=EditOutcome.CONFLICT, message="The descriptor changed. Read it again."
                )
            start = xml.find(request.before)
            if start < 0 or xml.find(request.before, start + 1) >= 0 or request.before == request.after:
                return DescriptorEditResult(
                    outcome=EditOutcome.REJECTED, message="The replacement needs one unique changed match."
                )
            candidate = xml[:start] + request.after + xml[start + len(request.before) :]
            updated = candidate.encode("utf-8")
            if len(updated) > MAX_AUTHORING_XML_LENGTH:
                return DescriptorEditResult(
                    outcome=EditOutcome.REJECTED, message="The edit exceeds the descriptor size limit."
                )
            if self._path == PROJECT_ACCEPTANCE_PATH:
                try:
                    BuildRequestV5.model_validate_json(updated)
                except ValidationError as error:
                    rejection = RejectedBuild.from_model_validation(error, prefix=(PROJECT_ACCEPTANCE_PATH.as_posix(),))
                    return DescriptorEditResult(outcome=EditOutcome.REJECTED, diagnostics=rejection.diagnostics)
            else:
                validation = self._validator.validate(candidate)
                if not validation.ok:
                    return DescriptorEditResult(outcome=EditOutcome.REJECTED, diagnostics=validation.diagnostics)
            if not self._files.replace_editable_project_file(
                self._path, raw, updated, max_bytes=MAX_AUTHORING_XML_LENGTH
            ):
                return DescriptorEditResult(
                    outcome=EditOutcome.CONFLICT, message="The descriptor changed. Read it again."
                )
        except (OSError, ValueError):
            return DescriptorEditResult(
                outcome=EditOutcome.REJECTED, message="The project file could not be replaced in the POSIX workspace."
            )
        return DescriptorEditResult(
            outcome=EditOutcome.UPDATED, descriptor_path=self._path, revision=sha256(updated).hexdigest()
        )

    def lint(self, request: LintRequest) -> LintResult:
        xml = request.xml
        if xml is None:
            try:
                if self._path.suffix.lower() != PROJECT_ENTRY_PATH.suffix:
                    raise ValueError("the descriptor must be an XML file")
                xml = self._files.read_project_file(self._path, max_bytes=MAX_AUTHORING_XML_LENGTH).decode("utf-8")
            except (OSError, ValueError):
                return LintResult.from_input_error("The saved XML descriptor is unreadable or exceeds the size limit.")
        result, graph = self._validator.validate_project(xml)
        # Only Build treats an incomplete graph as a failed check.
        steps = tuple(item for item in graph.diagnostics if item.rule is not None)
        return LintResult(
            ok=result.ok and not any(item.severity == RuleSeverity.ERROR for item in steps),
            include_analysis_complete=graph.entry_xml is not None,
            include_analysis_diagnostics=tuple(item for item in graph.diagnostics if item.rule is None),
            diagnostics=(*result.diagnostics, *steps),
        )
