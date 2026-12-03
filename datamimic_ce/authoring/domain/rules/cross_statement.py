# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""DM4xx — cross-statement rules: references between elements the engine only
checks at runtime (unknown targets) or not at all (duplicate names)."""

import ast
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.rules.base import LintContext, Rule
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.api import (
    EL_DATABASE,
    EL_ELEMENT,
    EL_GENERATE,
    EL_ID,
    EL_INCLUDE,
    EL_ITERATE,
    EL_KEY,
    EL_MEMSTORE,
    EL_MONGODB,
    EL_NESTED_KEY,
    EL_REFERENCE,
    EL_VARIABLE,
    EXPORTER_CONSOLE_EXPORTER,
    EXPORTER_LOG_EXPORTER,
    EXPORTER_TEST_RESULT_EXPORTER,
    ExportOperation,
)
from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    DynamicSourceKind,
    SourceFileFormat,
    source_allows_client,
    source_allows_memstore,
    source_dynamic_kind,
    source_file_format,
    source_file_format_for,
    supported_source_file_formats,
)
from datamimic_ce.errors import source_leaves_project

_GENERATES = (EL_GENERATE, EL_ITERATE)
_SOURCE_READERS = (*_GENERATES, EL_VARIABLE, EL_NESTED_KEY, EL_KEY, EL_ID, EL_ELEMENT, EL_REFERENCE)
_STATIC_TARGETS = {
    EXPORTER_CONSOLE_EXPORTER,
    EXPORTER_LOG_EXPORTER,
    EXPORTER_TEST_RESULT_EXPORTER,
}
# Dotted <clientId>.<op> write operations, derived from the engine's own enum so
# this rule cannot drift from what the exporter boundary accepts (SPOT).


def _client_operations(ctx: LintContext, target: str) -> tuple[ExportOperation, ...]:
    """The operations the family of the target's client accepts; all of them while the client is not declared."""
    client = target.partition(".")[0]
    for root in (ctx.root, *ctx.project[:1]):
        for element in root.iter(EL_DATABASE, EL_MONGODB):
            if element.get("id") == client:
                return ExportOperation.for_mongodb() if element.tag == EL_MONGODB else ExportOperation.for_rdbms()
    return ExportOperation.for_mongodb()


def _declared_ids(ctx: LintContext) -> tuple[set[str], set[str]]:
    """(client ids, memstore ids) a descriptor can reach. Memstores are shared across the whole project; a client
    is visible in its own file and, from the entry, in every step, because a step's clients end with that step."""
    roots = (ctx.root, *ctx.project)
    clients = {el.get("id") for root in (ctx.root, *ctx.project[:1]) for el in root.iter(EL_DATABASE, EL_MONGODB)}
    memstores = {el.get("id") for root in roots for el in root.iter(EL_MEMSTORE) if el.get("id")}
    return {c for c in clients if c}, {m for m in memstores if m}


def _is_python_source_expression(source: str) -> bool:
    """Mirror VariableTask's lazy ``evaluate_python_expression`` syntax gate."""
    try:
        ast.parse(source, mode="eval")
    except SyntaxError:
        return False
    return True


@dataclass(frozen=True)
class _SourceDiagnostic:
    evidence: str
    fix_context: str


def _source_is_declared(
    source: str,
    element_tag: str,
    source_type: str | None,
    clients: set[str],
    memstores: set[str],
) -> bool:
    return (
        source_file_format_for(element_tag, source, source_type) is not None
        or (source in clients and source_allows_client(element_tag, source_type))
        or (source in memstores and source_allows_memstore(element_tag, source_type))
    )


def _missing_project_file(
    source: str,
    element_tag: str,
    source_type: str | None,
    clients: set[str],
    memstores: set[str],
    project_dir: Path,
) -> bool:
    """A literal, project-relative file source that is not in the project directory. Sources resolve against the
    project directory, in an included step too. An interpolated value, a value outside the project and a declared
    client or memstore id are left to the runtime."""
    if source_file_format_for(element_tag, source, source_type) is None or source in clients or source in memstores:
        return False
    if any(marker in source for marker in ("{", "}", "__")) or source_leaves_project(source):
        return False
    return not (project_dir / source).is_file()  # the runtime reads descriptor_dir / source


def _dynamic_source_is_valid(
    source: str,
    element_tag: str,
    source_type: str | None,
) -> bool:
    dynamic_kind = source_dynamic_kind(element_tag, source_type)
    if dynamic_kind is DynamicSourceKind.BRACED_EXPRESSION:
        return source.startswith("{") and source.endswith("}")
    if dynamic_kind is DynamicSourceKind.PYTHON_EXPRESSION:
        return _is_python_source_expression(source)
    return False


def _unsupported_file_source_diagnostic(
    element_tag: str,
    source_type: str | None,
    known_format: SourceFileFormat,
) -> _SourceDiagnostic:
    supported = supported_source_file_formats(element_tag, source_type)
    allowed = ", ".join(file_format.value for file_format in supported) if supported else "no file formats"
    return _SourceDiagnostic(
        evidence=(
            f'<{element_tag}> type="{source_type}" does not support source suffix '
            f"'{known_format.value}' (allowed: {allowed})"
        ),
        fix_context=f"Use a source format supported by <{element_tag}> or another source element.",
    )


def _unknown_source_diagnostic(
    source: str,
    element_tag: str,
    source_type: str | None,
    clients: set[str],
    memstores: set[str],
    declarations_complete: bool,
) -> _SourceDiagnostic | None:
    known_format = source_file_format(source)
    if known_format is not None:
        return _unsupported_file_source_diagnostic(element_tag, source_type, known_format)
    if not declarations_complete or _dynamic_source_is_valid(source, element_tag, source_type):
        return None
    valid_ids: set[str] = set()
    if source_allows_client(element_tag, source_type):
        valid_ids.update(clients)
    if source_allows_memstore(element_tag, source_type):
        valid_ids.update(memstores)
    declared = f" Valid ids: {', '.join(sorted(valid_ids))}." if valid_ids else ""
    fix_context = f"Declare an allowed source id or select a supported file format.{declared}"
    if source_allows_memstore(element_tag, source_type):
        fix_context += f' For memory input add <memstore id="{source}"/> above its users.'
    return _SourceDiagnostic(
        evidence=f'<{element_tag}> source="{source}" is not a supported file or source id',
        fix_context=fix_context,
    )


def _check_target_entry(
    name: str,
    clients: set[str],
    memstores: set[str],
    buffered_exporter_names: frozenset[str],
    declarations_complete: bool,
    operations: tuple[ExportOperation, ...],
) -> tuple[str | None, str | None]:
    """Validate one parsed target entry name.

    Returns (evidence, fix_context) if the entry is invalid, or (None, None) if valid.
    """
    base = name.split(".", 1)[0]
    if "." in name:
        if declarations_complete and base not in clients:
            return (
                f"target '{name}' references undeclared client '{base}'",
                f'Declare <mongodb id="{base}"/> or <database id="{base}" .../>.',
            )
        operation = name.split(".", 1)[1]
        accepted = sorted(item.value for item in operations)
        if operation not in accepted:
            return (
                f"operation '{operation}' in target '{name}' is unknown",
                f"Client operations: {', '.join(accepted)}; plain clientId inserts.",
            )
        return (None, None)
    static_targets = _STATIC_TARGETS | buffered_exporter_names
    if declarations_complete and name not in static_targets and name not in clients and name not in memstores:
        valid = sorted(static_targets | clients | memstores)
        return (
            f"target '{name}' is not built-in or declared",
            f'For memory output add <memstore id="{name}"/> above the writer; known targets: {", ".join(valid)}.',
        )
    return (None, None)


class UnknownTarget(Rule):
    definition = authoring_rule_definition("DM401")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        clients, memstores = _declared_ids(ctx)
        for element in ctx.iter(*_GENERATES):
            target_attr = element.get("target")
            if not target_attr:
                continue
            try:
                # SPOT: the exact parser the engine uses (AST-based, param-safe)
                parsed = parse_function_string(target_attr)
            except ValueError as err:
                yield ctx.diag(UnknownTarget, element, evidence=f"target parser returned: {err}")
                continue
            for entry in parsed:
                function_name = entry["function_name"]
                if not isinstance(function_name, str):
                    yield ctx.diag(
                        UnknownTarget,
                        element,
                        evidence=f"target entry {function_name!r} is not a string target name",
                    )
                    continue
                evidence, fix_context = _check_target_entry(
                    function_name,
                    clients,
                    memstores,
                    ctx.buffered_exporter_names,
                    ctx.declarations_complete,
                    _client_operations(ctx, function_name),
                )
                if evidence is not None:
                    yield ctx.diag(UnknownTarget, element, evidence=evidence, fix_context=fix_context)


class DuplicateGenerateName(Rule):
    definition = authoring_rule_definition("DM403")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for parent in ctx.iter():
            seen: dict[str, etree._Element] = {}
            for child in parent:
                if not isinstance(child.tag, str) or child.tag not in _GENERATES:
                    continue
                name = child.get("name")
                if name is None:
                    continue
                if name in seen:
                    yield ctx.diag(
                        DuplicateGenerateName,
                        child,
                        evidence=f'sibling generate name="{name}" occurs more than once',
                    )
                seen.setdefault(name, child)


class ClientMemstoreIdCollision(Rule):
    definition = authoring_rule_definition("DM409")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        # One owner of id uniqueness: source and target readers resolve a bare id as a memstore
        # or as a client in different orders, so an id shared by both kinds is refused here.
        # Reported on the client, which lives in the entry; the memstores come from the whole project, so a
        # memstore declared in an included step collides with it too.
        _, memstores = _declared_ids(ctx)
        exporters = _STATIC_TARGETS | ctx.buffered_exporter_names
        for element in ctx.iter(EL_DATABASE, EL_MONGODB):
            client_id = element.get("id")
            if client_id and client_id in exporters:
                # A bare target names the built-in exporter first, so the client is never the one written (#730).
                yield ctx.diag(
                    ClientMemstoreIdCollision,
                    element,
                    evidence=f'<{etree.QName(element).localname} id="{client_id}"> reuses a built-in exporter name',
                    fix_context=f'Rename the client: "{client_id}" already names the {client_id} exporter.',
                )
            elif client_id and client_id in memstores:
                yield ctx.diag(
                    ClientMemstoreIdCollision,
                    element,
                    evidence=f'<{etree.QName(element).localname} id="{client_id}"> reuses a declared memstore id',
                    fix_context=f'Rename the memstore or the client so "{client_id}" names only one of them.',
                )


class UnknownSource(Rule):
    definition = authoring_rule_definition("DM402")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        clients, memstores = _declared_ids(ctx)
        for element in ctx.iter(*_SOURCE_READERS):
            source = element.get("source")
            if not source:
                continue
            element_tag = str(element.tag)
            source_type = element.get("type")
            if _source_is_declared(source, element_tag, source_type, clients, memstores):
                if ctx.project_dir is not None and _missing_project_file(
                    source, element_tag, source_type, clients, memstores, ctx.project_dir
                ):
                    # Advisory: a run can write the file first, so the run's located I101 stays the authority.
                    yield ctx.diag(
                        UnknownSource,
                        element,
                        evidence=f'<{element_tag}> source="{source}" was not found in the project directory',
                        severity=UnknownSource.definition.severity_for(advisory=True),
                        attribute="source",
                    )
                continue
            diagnostic = _unknown_source_diagnostic(
                source, element_tag, source_type, clients, memstores, ctx.declarations_complete
            )
            if diagnostic is None:
                continue
            yield ctx.diag(
                UnknownSource,
                element,
                evidence=diagnostic.evidence,
                fix_context=diagnostic.fix_context,
            )


class IgnoredMemstoreSelector(Rule):
    definition = authoring_rule_definition("DM410")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        _, memstores = _declared_ids(ctx)
        for element in ctx.iter(*_GENERATES):
            source = element.get("source")
            if (
                source
                and source in memstores
                and not any(char in source for char in "{}$")
                and element.get("selector") is not None
                and element.get("sourceScripted", "").strip().lower() not in {"true", "1"}
                and source_file_format_for(EL_GENERATE, source, element.get("type")) is None
            ):
                yield ctx.diag(IgnoredMemstoreSelector, element, attribute="selector")


class MissingInclude(Rule):
    definition = authoring_rule_definition("DM405")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        if ctx.base_dir is None:
            return  # inline XML: relative includes are not resolvable, don't false-positive
        for element in ctx.iter(EL_INCLUDE):
            uri = element.get("uri")
            if not uri or "{" in uri:  # dynamic {var} uris resolve at runtime
                continue
            if not (ctx.base_dir / uri).is_file():
                yield ctx.diag(
                    MissingInclude,
                    element,
                    evidence=f'uri="{uri}" does not resolve beside the descriptor',
                )


RULES: tuple[type[Rule], ...] = (
    UnknownTarget,
    UnknownSource,
    MissingInclude,
    DuplicateGenerateName,
    ClientMemstoreIdCollision,
    IgnoredMemstoreSelector,
)
