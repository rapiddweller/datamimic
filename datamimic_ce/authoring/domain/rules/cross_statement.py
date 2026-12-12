# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""DM4xx — cross-statement rules: references between elements the engine only
checks at runtime (unknown targets) or not at all (duplicate names)."""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.domain.include_sites import include_sites
from datamimic_ce.authoring.domain.rule_catalog import authoring_rule_definition
from datamimic_ce.authoring.domain.rules.base import LintContext, Rule
from datamimic_ce.authoring.domain.xml_diagnostics import Diagnostic
from datamimic_ce.engine.dsl.api import (
    DIAGNOSTIC_EXPORTERS,
    EL_GENERATE,
    EL_MEMSTORE,
    EL_MONGODB,
    attribute_is_true,
)
from datamimic_ce.engine.dsl.targets import ExportOperation, ExportTarget, parse_export_targets
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import DATABASE_TAGS, GENERATE_TAGS
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceCapability,
    source_capability_for,
    source_file_format,
    source_file_format_for,
)
from datamimic_ce.errors import source_leaves_project


def _declared_clients(ctx: LintContext) -> dict[str, tuple[ExportOperation, ...]]:
    """Local client declarations precede entry declarations. Sibling steps are out of scope."""
    clients: dict[str, tuple[ExportOperation, ...]] = {}
    for root in (ctx.root, *ctx.project[:1]):
        for element in root.iter(*DATABASE_TAGS):
            name = element.get("id")
            if name and name not in clients:
                clients[name] = (
                    ExportOperation.for_mongodb() if element.tag == EL_MONGODB else ExportOperation.for_rdbms()
                )
    return clients


def _declared_memstores(ctx: LintContext) -> set[str]:
    """Memstores are shared across the entire include graph."""
    return {name for root in (ctx.root, *ctx.project) for el in root.iter(EL_MEMSTORE) if (name := el.get("id"))}


@dataclass(frozen=True)
class _SourceDiagnostic:
    evidence: str
    fix_context: str


def _missing_project_file(source: str, project_dir: Path) -> bool:
    """Check only literal paths in the project. Runtime resolves interpolated sources."""
    if any(marker in source for marker in ("{", "}", "__")) or source_leaves_project(source):
        return False
    return not (project_dir / source).is_file()


def _unknown_source_diagnostic(
    source: str,
    capability: SourceCapability,
    source_type: str | None,
    clients: set[str],
    memstores: set[str],
    declarations_complete: bool,
) -> _SourceDiagnostic | None:
    element_tag = capability.element
    known_format = source_file_format(source)
    if known_format is not None:
        supported = sorted(capability.file_formats, key=lambda fmt: (-len(fmt.value), fmt.value))
        allowed = ", ".join(fmt.value for fmt in supported) or "no file formats"
        return _SourceDiagnostic(
            evidence=(
                f'<{element_tag}> type="{source_type}" does not support source suffix '
                f"'{known_format.value}' (allowed: {allowed})"
            ),
            fix_context=f"Use a source format supported by <{element_tag}> or another source element.",
        )
    if not declarations_complete or capability.accepts_expression(source):
        return None
    if not capability.allows_client and not capability.allows_memstore:
        formats = ", ".join(fmt.value for fmt in capability.file_formats)
        return _SourceDiagnostic(
            evidence=f'<{element_tag}> source="{source}" is not a supported file for type="{source_type}"',
            fix_context=f"Use a file with one of these suffixes: {formats}.",
        )
    valid_ids: set[str] = set()
    if capability.allows_client:
        valid_ids.update(clients)
    if capability.allows_memstore:
        valid_ids.update(memstores)
    declared = f" Valid ids: {', '.join(sorted(valid_ids))}." if valid_ids else ""
    fix_context = f"Declare an allowed source id or select a supported file format.{declared}"
    if capability.allows_memstore:
        fix_context += f' For memory input add <memstore id="{source}"/> above its users.'
    return _SourceDiagnostic(
        evidence=f'<{element_tag}> source="{source}" is not a supported file or source id',
        fix_context=fix_context,
    )


def _check_target_entry(
    target: ExportTarget,
    clients: dict[str, tuple[ExportOperation, ...]],
    memstores: set[str],
    static_targets: frozenset[str],
    declarations_complete: bool,
) -> tuple[str | None, str | None]:
    """Validate a parsed declaration against the clients and exporters visible to this document."""
    name = target.name
    if target.suffix is not None:
        base = target.base_name
        if declarations_complete and base not in clients:
            return (
                f"target '{name}' references undeclared client '{base}'",
                f'Declare <mongodb id="{base}"/> or <database id="{base}" .../>.',
            )
        # An incomplete include graph cannot rule out either database family.
        operations = clients.get(base)
        if operations is None:
            operations = tuple(ExportOperation)
        if target.operation not in operations:
            accepted = sorted(item.value for item in operations)
            return (
                f"operation '{target.suffix}' in target '{name}' is unknown",
                f"Client operations: {', '.join(accepted)}; plain clientId inserts.",
            )
        return (None, None)
    if declarations_complete and name not in static_targets and name not in clients and name not in memstores:
        valid = sorted(static_targets | clients.keys() | memstores)
        return (
            f"target '{name}' is not built-in or declared",
            f'For memory output add <memstore id="{name}"/> above the writer; known targets: {", ".join(valid)}.',
        )
    return (None, None)


class UnknownTarget(Rule):
    definition = authoring_rule_definition("DM401")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        clients = _declared_clients(ctx)
        memstores = _declared_memstores(ctx)
        static_targets = ctx.buffered_exporter_names.union(DIAGNOSTIC_EXPORTERS)
        for element in ctx.iter(*GENERATE_TAGS):
            target_attr = element.get("target")
            if not target_attr:
                continue
            try:
                parsed = parse_export_targets(target_attr)
            except ValueError as err:
                yield ctx.diag(UnknownTarget, element, evidence=f"target parser returned: {err}")
                continue
            for target in parsed:
                evidence, fix_context = _check_target_entry(
                    target, clients, memstores, static_targets, ctx.declarations_complete
                )
                if evidence is not None:
                    yield ctx.diag(UnknownTarget, element, evidence=evidence, fix_context=fix_context)


class DuplicateGenerateName(Rule):
    definition = authoring_rule_definition("DM403")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        for parent in ctx.iter():
            seen: dict[str, etree._Element] = {}
            for child in parent:
                if not isinstance(child.tag, str) or child.tag not in GENERATE_TAGS:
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
        memstores = _declared_memstores(ctx)
        exporters = ctx.buffered_exporter_names.union(DIAGNOSTIC_EXPORTERS)
        for element in ctx.iter(*DATABASE_TAGS):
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
        clients = set(_declared_clients(ctx))
        memstores = _declared_memstores(ctx)
        for element in ctx.iter():
            source = element.get("source")
            if not source:
                continue
            element_tag = str(element.tag)
            source_type = element.get("type")
            capability = source_capability_for(element_tag, source_type)
            if capability is None:
                continue
            if (source in clients and capability.allows_client) or (source in memstores and capability.allows_memstore):
                continue
            if capability.file_format(source) is not None:
                if (
                    ctx.project_dir is not None
                    and source not in clients
                    and source not in memstores
                    and _missing_project_file(source, ctx.project_dir)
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
                source, capability, source_type, clients, memstores, ctx.declarations_complete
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
        memstores = _declared_memstores(ctx)
        for element in ctx.iter(*GENERATE_TAGS):
            source = element.get("source")
            if (
                source
                and source in memstores
                and not any(char in source for char in "{}$")
                and element.get("selector", "").strip()
                and not attribute_is_true(element.get("sourceScripted"))
                and source_file_format_for(EL_GENERATE, source, element.get("type")) is None
            ):
                yield ctx.diag(IgnoredMemstoreSelector, element, attribute="selector")


class MissingInclude(Rule):
    definition = authoring_rule_definition("DM405")

    def check(self, ctx: LintContext) -> Iterable[Diagnostic]:
        if ctx.base_dir is None:
            return  # inline XML: relative includes are not resolvable, don't false-positive
        for site in include_sites(ctx.root):
            uri = site.uri
            if not uri or "{" in uri:  # dynamic {var} uris resolve at runtime
                continue
            if not (ctx.base_dir / uri).is_file():
                yield ctx.diag(
                    MissingInclude,
                    site.node,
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
