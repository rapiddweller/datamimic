# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Surgical single-element XML attribute editing with revision checks and candidate validation."""

from __future__ import annotations

import difflib
import html
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PurePosixPath

from datamimic_ce.authoring.application.build import BuildPreflight
from datamimic_ce.authoring.application.candidate import validate_candidate, write_validated_edits
from datamimic_ce.authoring.domain.build_rules import catalog_diagnostic
from datamimic_ce.authoring.domain.candidate import CandidateFileEdit, CandidateWriteFailure
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.diagnostics import AuthoringRuleId, Diagnostic, DiagnosticPhase
from datamimic_ce.authoring.domain.element_edit import ElementEditOutcome, ElementEditRequest, ElementEditResult
from datamimic_ce.authoring.domain.include_sites import XML_SUFFIX, portable_file
from datamimic_ce.authoring.domain.model_overview import InspectionOutcome
from datamimic_ce.authoring.domain.requests import validate_editable_project_path
from datamimic_ce.authoring.domain.rule_catalog import RuleSeverity
from datamimic_ce.authoring.ports import ProjectFiles

_XML_NAME = re.compile(r"^[A-Za-z_:][A-Za-z0-9_.:-]*$")
_NAME_START = re.compile(r"[A-Za-z_:]")
_NAME_REST = re.compile(r"[A-Za-z0-9_.:-]*")
_NEWLINE = re.compile(r"\r\n|\r|\n")
_SKIP_CONSTRUCT = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<!.*?>|</.*?>", re.DOTALL)
_ATTR_CLOSE = re.compile(r"(?P<ws>[ \t\r\n]*)(?P<close>/>|>)")
_ATTR_PART = re.compile(
    r"(?P<ws>[ \t\r\n]*)(?P<name>[A-Za-z_:][A-Za-z0-9_.:-]*)[ \t\r\n]*=[ \t\r\n]*(?P<quote>[\"'])",
)
_DOUBLE_QUOTES = frozenset({'"'})
_NAME_ATTR = "name"


@dataclass(frozen=True, slots=True)
class _AttrSpan:
    name: str
    attr_start: int
    value_start: int
    value_end: int
    attr_end: int
    quote: str
    unescaped_value: str


@dataclass(frozen=True, slots=True)
class _OpenTagSpan:
    tag: str
    line: int
    start: int
    close_start: int
    end: int
    attrs: tuple[_AttrSpan, ...]

    def attr_map(self) -> dict[str, _AttrSpan]:
        return {attr.name: attr for attr in self.attrs}


def _escape_attr_value(value: str, quote: str) -> str:
    escaped = html.escape(value, quote=False)
    return escaped.replace('"', "&quot;") if quote in _DOUBLE_QUOTES else escaped.replace("'", "&apos;")


def _count_newlines(chunk: str) -> int:
    return len(_NEWLINE.findall(chunk))


def _scan_open_tag(text: str, start: int, start_line: int) -> tuple[_OpenTagSpan, int, int]:
    name_match = _NAME_REST.match(text, start + 1)
    if name_match is None:
        raise ValueError("Invalid XML tag name.")
    tag = text[start + 1 : name_match.end()]
    pos = name_match.end()
    attrs: list[_AttrSpan] = []

    while pos < len(text):
        close_match = _ATTR_CLOSE.match(text, pos)
        if close_match is not None:
            ws = close_match.group("ws")
            close_token = close_match.group("close")
            close_start = pos if len(close_token) > 1 and ws else close_match.start("close")
            end = close_match.end()
            return (
                _OpenTagSpan(
                    tag=tag,
                    line=start_line,
                    start=start,
                    close_start=close_start,
                    end=end,
                    attrs=tuple(attrs),
                ),
                end,
                start_line + _count_newlines(text[start:end]),
            )
        attr_match = _ATTR_PART.match(text, pos)
        if attr_match is None:
            raise ValueError("Invalid XML attribute syntax.")
        quote = attr_match.group("quote")
        value_start = attr_match.end()
        value_end = text.find(quote, value_start)
        if value_end < 0:
            raise ValueError("Unterminated XML attribute value.")
        pos = value_end + 1
        attrs.append(
            _AttrSpan(
                name=attr_match.group("name"),
                attr_start=attr_match.start(),
                value_start=value_start,
                value_end=value_end,
                attr_end=pos,
                quote=quote,
                unescaped_value=html.unescape(text[value_start:value_end]),
            )
        )
    raise ValueError("Unterminated XML opening tag.")


def _find_matching_open_tags(text: str, target_line: int, tag: str, name: str | None) -> list[_OpenTagSpan]:
    matches: list[_OpenTagSpan] = []
    pos = 0
    line = 1
    while pos < len(text):
        lt = text.find("<", pos)
        if lt < 0:
            break
        line += _count_newlines(text[pos:lt])
        skip_match = _SKIP_CONSTRUCT.match(text, lt)
        if skip_match is not None:
            end = skip_match.end()
            line += _count_newlines(text[lt:end])
            pos = end
            continue
        if _NAME_START.match(text, lt + 1) is not None:
            span, pos, line = _scan_open_tag(text, lt, line)
            if span.line == target_line and span.tag == tag:
                if name is None:
                    matches.append(span)
                else:
                    name_attr = span.attr_map().get(_NAME_ATTR)
                    if name_attr is not None and name_attr.unescaped_value == name:
                        matches.append(span)
            continue
        pos = lt + 1
    return matches


def rewrite_xml_element_attributes(
    xml_text: str,
    *,
    line: int,
    tag: str,
    name: str | None,
    set_attributes: dict[str, str],
    remove_attributes: tuple[str, ...],
) -> str:
    """Edit only the requested attributes inside one matching XML opening tag."""
    if not set_attributes and not remove_attributes:
        raise ValueError("Provide at least one attribute to set or remove.")
    overlap = set(set_attributes) & set(remove_attributes)
    if overlap:
        raise ValueError(f"Attributes cannot be both set and removed: {', '.join(sorted(overlap))}.")
    for attr_name in (*set_attributes.keys(), *remove_attributes):
        if not _XML_NAME.fullmatch(attr_name):
            raise ValueError(f"Invalid XML attribute name: {attr_name!r}.")

    matches = _find_matching_open_tags(xml_text, line, tag, name)
    selector = f"<{tag} name={name!r}>" if name is not None else f"<{tag}>"
    if not matches:
        raise ValueError(f"No {selector} opening tag found on line {line}.")
    if len(matches) > 1:
        raise ValueError(f"Ambiguous target: {len(matches)} {selector} opening tags found on line {line}.")

    span = matches[0]
    existing = span.attr_map()
    remove_set = set(remove_attributes)

    # Apply span replacements from right to left so earlier offsets remain exact.
    replacements: list[tuple[int, int, str]] = []
    for attr_name in remove_set:
        attr = existing.get(attr_name)
        if attr is not None:
            replacements.append((attr.attr_start, attr.attr_end, ""))
    insertions: list[str] = []
    for attr_name, raw_value in set_attributes.items():
        attr = existing.get(attr_name)
        if attr is not None:
            escaped = _escape_attr_value(raw_value, attr.quote)
            replacements.append((attr.value_start, attr.value_end, escaped))
        else:
            escaped = _escape_attr_value(raw_value, '"')
            insertions.append(f' {attr_name}="{escaped}"')

    if insertions:
        replacements.append((span.close_start, span.close_start, "".join(insertions)))

    updated = xml_text
    for rep_start, rep_end, rep_text in sorted(replacements, key=lambda item: (item[0], item[1]), reverse=True):
        updated = updated[:rep_start] + rep_text + updated[rep_end:]
    return updated


def _diagnostic(message: str, file: str) -> Diagnostic:
    return catalog_diagnostic(AuthoringRuleId.INPUT, message, phase=DiagnosticPhase.MODEL, path=(file,))


def _unified_diff(file: str, before: str, after: str) -> str:
    return "".join(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{file}",
            tofile=f"b/{file}",
        )
    )


def edit_element(
    files: ProjectFiles,
    preflight: BuildPreflight,
    exporters: frozenset[str],
    request: ElementEditRequest,
) -> ElementEditResult:
    """Apply or preview one surgical attribute edit validated through ``validate_candidate``."""
    try:
        path = validate_editable_project_path(PurePosixPath(request.file))
        if not portable_file(path) or path.as_posix() != request.file or path.suffix.lower() != XML_SUFFIX:
            return ElementEditResult.from_input_error(
                "file must be a portable project-relative XML descriptor path.",
                request.file,
                dry_run=request.dry_run,
            )
    except ValueError:
        return ElementEditResult.from_input_error(
            "file must be a portable project-relative XML descriptor path.",
            request.file,
            dry_run=request.dry_run,
        )

    try:
        current_bytes = files.read_editable_project_file(path, max_bytes=MAX_AUTHORING_XML_LENGTH)
        current_text = current_bytes.decode("utf-8")
    except (OSError, ValueError):
        return ElementEditResult.from_input_error(
            "Target XML descriptor could not be read as UTF-8 within size limit.",
            request.file,
            dry_run=request.dry_run,
        )

    current_revision = sha256(current_bytes).hexdigest()
    if current_revision != request.expected_revision:
        return ElementEditResult(
            outcome=ElementEditOutcome.CONFLICT,
            file=request.file,
            previous_revision=current_revision,
            dry_run=request.dry_run,
            diagnostics=(_diagnostic("Stale revision. Read the current file again.", request.file),),
        )

    try:
        updated_text = rewrite_xml_element_attributes(
            current_text,
            line=request.line,
            tag=request.tag,
            name=request.name,
            set_attributes=request.set_attributes,
            remove_attributes=request.remove_attributes,
        )
    except ValueError as exc:
        return ElementEditResult(
            outcome=ElementEditOutcome.REJECTED,
            file=request.file,
            previous_revision=current_revision,
            dry_run=request.dry_run,
            diagnostics=(_diagnostic(str(exc), request.file),),
        )

    if updated_text == current_text:
        return ElementEditResult(
            outcome=ElementEditOutcome.REJECTED,
            file=request.file,
            previous_revision=current_revision,
            dry_run=request.dry_run,
            diagnostics=(_diagnostic("Edit produced no changes to the target element.", request.file),),
        )

    updated_bytes = updated_text.encode("utf-8")
    if len(updated_bytes) > MAX_AUTHORING_XML_LENGTH:
        return ElementEditResult(
            outcome=ElementEditOutcome.REJECTED,
            file=request.file,
            previous_revision=current_revision,
            dry_run=request.dry_run,
            diagnostics=(_diagnostic("Edited descriptor exceeds the size limit.", request.file),),
        )

    new_revision = sha256(updated_bytes).hexdigest()
    diff = _unified_diff(request.file, current_text, updated_text)
    edit = CandidateFileEdit(path=request.file, content=updated_text, expected_revision=request.expected_revision)
    validation = validate_candidate(files, preflight, (edit,), exporters, product=None, identify=False)
    has_error = validation.outcome == InspectionOutcome.REJECTED or any(
        item.severity == RuleSeverity.ERROR for item in validation.diagnostics
    )
    if has_error:
        return ElementEditResult(
            outcome=ElementEditOutcome.REJECTED,
            file=request.file,
            previous_revision=current_revision,
            new_revision=new_revision,
            diff=diff,
            dry_run=request.dry_run,
            validation=validation,
            diagnostics=validation.diagnostics,
        )

    if request.dry_run:
        return ElementEditResult(
            outcome=ElementEditOutcome.DRY_RUN,
            file=request.file,
            previous_revision=current_revision,
            new_revision=new_revision,
            diff=diff,
            dry_run=True,
            validation=validation,
        )

    applied = write_validated_edits(files, (edit,), validation)
    if not applied.files_written:
        return ElementEditResult(
            outcome=ElementEditOutcome.CONFLICT
            if applied.write_failure == CandidateWriteFailure.CONFLICT
            else ElementEditOutcome.REJECTED,
            file=request.file,
            previous_revision=current_revision,
            dry_run=False,
            validation=validation,
            diagnostics=applied.diagnostics,
        )
    return ElementEditResult(
        outcome=ElementEditOutcome.APPLIED,
        file=request.file,
        previous_revision=current_revision,
        new_revision=applied.files_written[0].revision,
        diff=diff,
        dry_run=False,
        validation=validation,
    )
