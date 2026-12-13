# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve static facts from in-memory DSL declarations without workspace or runtime access."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from types import MappingProxyType

from lxml import etree

from datamimic_ce.authoring.domain.acceptance_references import acceptance_facts
from datamimic_ce.authoring.domain.include_sites import include_sites, portable_file
from datamimic_ce.authoring.domain.model_facts import (
    Declaration,
    InspectionScope,
    ModelFacts,
    ParentFieldUsage,
    declared_name,
)
from datamimic_ce.authoring.domain.model_overview import (
    EndpointKind,
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLocation,
)
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.authoring.domain.script_semantics import ScriptScope, exact_scope_field_reference
from datamimic_ce.engine.dsl.api import EL_ELEMENT, EL_EXECUTE, EL_FIELD, EL_REFERENCE, EL_SETUP, EL_VARIABLE
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_source
from datamimic_ce.engine.dsl.targets import parse_export_targets, resolve_target_client, split_targets
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_CONVERTER, ATTR_GENERATOR
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import DATABASE_TAGS, GENERATE_TAGS, KEY_TAGS

_FIELD_TAGS = frozenset({*KEY_TAGS, "attribute", "reference", "nestedKey", "array", "list"})
_MAX_INCLUDE_SITES = 20


def _endpoint(
    value: str | None, clients: frozenset[str], exporters: frozenset[str], *, target: bool
) -> OverviewEndpoint:
    if value is None:
        return OverviewEndpoint(kind=EndpointKind.NONE)
    if any(c in value for c in "{}$"):
        return OverviewEndpoint(kind=EndpointKind.DYNAMIC)
    if target:
        try:
            calls = parse_export_targets(value)
        except (ValueError, RecursionError):
            return OverviewEndpoint(kind=EndpointKind.UNKNOWN)
        if len(calls) != 1:
            return OverviewEndpoint(kind=EndpointKind.UNKNOWN)
        value, operation = resolve_target_client(calls[0])
        if operation is not None:
            return (
                OverviewEndpoint(kind=EndpointKind.CLIENT, value=value)
                if value in clients
                else OverviewEndpoint(kind=EndpointKind.UNKNOWN)
            )
    if value in clients:
        return OverviewEndpoint(kind=EndpointKind.CLIENT, value=value)
    if target and value in exporters:
        return OverviewEndpoint(kind=EndpointKind.EXPORTER, value=value)
    if not target and portable_file(PurePosixPath(value)):
        return OverviewEndpoint(kind=EndpointKind.FILE, value=value)
    return OverviewEndpoint(kind=EndpointKind.UNKNOWN)


_VALUE_TRANSFORMS = (
    "converter",
    "nullQuota",
    "condition",
    "pattern",
    "constant",
    "values",
    "generator",
    "defaultValue",
    "inDateFormat",
    "outDateFormat",
    "type",
)


def _parent_copy(node: etree._Element) -> str | None:
    """The parent field that a named direct <key>/<id> of a named nested generate copies verbatim, else None."""
    container = node.getparent()
    script = node.get("script")
    if (
        node.tag not in KEY_TAGS
        or script is None
        or declared_name(node.get("name")) is None
        or container is None
        or container.tag not in GENERATE_TAGS
        or declared_name(container.get("name")) is None
    ):
        return None
    parent = next((a for a in container.iterancestors() if a.tag in GENERATE_TAGS), None)
    if parent is None or declared_name(parent.get("name")) is None:
        return None
    return exact_scope_field_reference(script, ScriptScope.PARENT)


_INTERPOLATION_MARKS = frozenset("{}")
_OPAQUE_MARKS = dict.fromkeys((ATTR_GENERATOR, ATTR_CONVERTER), _INTERPOLATION_MARKS.union("("))


def _opaque(node: etree._Element) -> bool:
    # Only a copy that becomes a captured ParentFieldUsage is a resolved reference; any other script stays opaque.
    copies_parent = _parent_copy(node) is not None
    return (
        node.tag == EL_EXECUTE
        or (node.tag == EL_VARIABLE and node.get("source") is not None)
        or any(
            key in node.attrib
            for key in (
                *(() if copies_parent else ("script",)),
                "condition",
                "where",
                "string",
                "defaultValue",
                "sourceScripted",
                "selector",
                "iterationSelector",
            )
        )
        or any(not _OPAQUE_MARKS.get(key, _INTERPOLATION_MARKS).isdisjoint(value) for key, value in node.attrib.items())
    )


def _identity(revision: str, uri: str, node: etree._Element, column: str | None = None) -> str:
    address = (revision, uri, node.getroottree().getpath(node), column)
    return sha256(json.dumps(address).encode()).hexdigest()


def _fields(
    node: etree._Element, name: str, source: OverviewEndpoint, location: OverviewLocation, revision: str | None
) -> tuple[tuple[OverviewField, ...], tuple[OverviewDiagnostic, ...]]:
    uri = location.file
    fields: list[OverviewField] = []
    diagnostics: list[OverviewDiagnostic] = []

    def identity(element: etree._Element, column: str | None = None) -> str | None:
        return _identity(revision, uri, element, column) if revision else None

    def walk(parent: etree._Element, prefix: tuple[str, ...]) -> None:
        for child in parent:
            if not isinstance(child.tag, str) or child.tag in GENERATE_TAGS:
                continue
            if child.tag == EL_ELEMENT:
                diagnostics.append(
                    OverviewDiagnostic(
                        code="unresolved_field_shape",
                        location=OverviewLocation(file=uri, line=child.sourceline),
                    )
                )
                continue
            # Composite references write each field target, not the reference's
            # own name (which is only a label in this form).
            if child.tag == EL_REFERENCE and any(grandchild.tag == EL_FIELD for grandchild in child):
                for mapping in child.iterchildren(EL_FIELD):
                    # The DSL parser takes mapping attributes literally.
                    target_name = mapping.get("target")
                    if not target_name:
                        diagnostics.append(
                            OverviewDiagnostic(
                                code="unknown_field_name",
                                location=OverviewLocation(file=uri, line=mapping.sourceline),
                            )
                        )
                    else:
                        fields.append(
                            OverviewField(
                                name=target_name,
                                kind=EL_REFERENCE,
                                path=(*prefix, target_name),
                                location=OverviewLocation(file=uri, line=mapping.sourceline),
                                field_id=identity(mapping),
                            )
                        )
                continue
            field_name = declared_name(child.get("name")) if child.tag in _FIELD_TAGS else None
            if child.tag in _FIELD_TAGS and field_name is None:
                diagnostics.append(
                    OverviewDiagnostic(
                        code="unknown_field_name",
                        location=OverviewLocation(file=uri, line=child.sourceline),
                    )
                )
            field_path = (*prefix, field_name) if field_name else prefix
            if field_name:
                fields.append(
                    OverviewField(
                        name=field_name,
                        kind=child.tag,
                        path=field_path,
                        location=OverviewLocation(file=uri, line=child.sourceline),
                        field_id=identity(child),
                    )
                )
            walk(child, field_path)

    walk(node, (name,))
    if source.kind == EndpointKind.FILE and node.get("columns"):
        existing = {field.path for field in fields}
        for raw_column in node.get("columns", "").split(","):
            column = declared_name(raw_column.strip())
            if column is None:
                diagnostics.append(OverviewDiagnostic(code="unknown_field_name", location=location))
            elif (name, column) not in existing:
                fields.append(
                    OverviewField(
                        name=column,
                        kind="column",
                        path=(name, column),
                        location=location,
                        field_id=identity(node, column),
                    )
                )
                existing.add((name, column))

    return tuple(fields), tuple(diagnostics)


@dataclass(slots=True)
class StaticDescriptors:
    """Hold only the current inspection's syntax until all include and Acceptance digests are known."""

    _documents: dict[str, etree._Element] = field(default_factory=dict, init=False)
    _sites: dict[str, list[tuple[str, etree._Element]]] = field(default_factory=dict, init=False)
    _site_counts: Counter[str] = field(default_factory=Counter, init=False)

    def add(self, uri: str, xml: str, *, identify: bool) -> Iterator[PurePosixPath | OverviewDiagnostic]:
        """Parse once and return the lexical include stream in document order."""
        try:
            root = parse_xml_source(xml)
        except (etree.XMLSyntaxError, DTDForbiddenError) as exc:
            raise ValueError("Invalid descriptor") from exc
        self._documents[uri] = root
        return self._includes(uri, root, identify=identify)

    def _includes(
        self, uri: str, root: etree._Element, *, identify: bool
    ) -> Iterator[PurePosixPath | OverviewDiagnostic]:
        if root.tag != EL_SETUP:
            yield OverviewDiagnostic(code="unknown_descriptor_root", location=OverviewLocation(file=uri))
        for site in include_sites(root):
            include = site.node
            child = site.inspection_path
            if child is None:
                yield OverviewDiagnostic(
                    code="unknown_include", location=OverviewLocation(file=uri, line=include.sourceline)
                )
                continue
            if identify:
                child_uri = child.as_posix()
                self._site_counts[child_uri] += 1
                if self._site_counts[child_uri] <= _MAX_INCLUDE_SITES:
                    self._sites.setdefault(child_uri, []).append((uri, include))
            yield child

    def resolve(
        self,
        exporters: frozenset[str],
        *,
        scope: InspectionScope,
        revision: str | None,
        acceptance: BuildRequestV5 | None,
        diagnostics: tuple[OverviewDiagnostic, ...],
    ) -> ModelFacts:
        include_sites: dict[str, tuple[OverviewIncludeSite, ...]] = {}
        if revision:
            for included_uri, nodes in self._sites.items():
                sites: list[OverviewIncludeSite] = []
                for uri, node in nodes:
                    parent = next((a for a in node.iterancestors() if a.tag in GENERATE_TAGS), None)
                    sites.append(
                        OverviewIncludeSite(
                            location=OverviewLocation(file=uri, line=node.sourceline),
                            include_site_id=_identity(revision, uri, node),
                            enclosing_product_id=_identity(revision, uri, parent) if parent is not None else None,
                        )
                    )
                include_sites[included_uri] = tuple(sites)

        product = scope.product
        clients = frozenset(
            identifier
            for root in self._documents.values()
            for node in root.iter("memstore", *DATABASE_TAGS)
            if (identifier := declared_name(node.get("id"))) is not None
        )
        opaque_locations: list[OverviewLocation] = []
        if scope.references or scope.relationships:
            for uri, root in self._documents.items():
                for node in root.iter():
                    if _opaque(node):
                        opaque_locations.append(OverviewLocation(file=uri, line=node.sourceline))
                        break

        declarations: list[Declaration] = []
        parent_usages: list[ParentFieldUsage] = []
        name_counts: Counter[str] = Counter()
        indexes: dict[etree._Element, int] = {}
        for uri, root in self._documents.items():
            for node in root.iter(*GENERATE_TAGS):
                declaration_index = len(declarations)
                indexes[node] = declaration_index
                name = declared_name(node.get("name"))
                location = OverviewLocation(file=uri, line=node.sourceline)
                source = _endpoint(node.get("source"), clients, exporters, target=False)
                targets = tuple(
                    _endpoint(part, clients, exporters, target=True) for part in split_targets(node.get("target"))
                )
                parent = next((a for a in node.iterancestors() if a.tag in GENERATE_TAGS), None)
                count = node.get("count")
                fields = None
                field_diagnostics: tuple[OverviewDiagnostic, ...] = ()
                if name is not None:
                    name_counts[name] += 1
                    if product == name or scope.relationships:
                        fields, field_diagnostics = _fields(node, name, source, location, revision)
                parent_name = declared_name(parent.get("name")) if parent is not None else None
                declaration_id = (
                    _identity(revision, uri, node)
                    if revision and (product is None or product == name or scope.relationships)
                    else None
                )
                parent_declaration_id = _identity(revision, uri, parent) if revision and parent is not None else None
                parent_declaration_index = indexes[parent] if parent is not None else None
                if (scope.references or scope.relationships) and name is not None and parent_name is not None:
                    for child in node.iterchildren(*KEY_TAGS):
                        child_name = declared_name(child.get("name"))
                        parent_field = _parent_copy(child)
                        if child_name is not None and parent_field is not None:
                            parent_usages.append(
                                ParentFieldUsage(
                                    child_product=name,
                                    child_field=child_name,
                                    child_declaration_id=declaration_id,
                                    child_field_id=_identity(revision, uri, child) if revision else None,
                                    parent_product=parent_name,
                                    parent_field=parent_field,
                                    parent_declaration_id=parent_declaration_id,
                                    location=OverviewLocation(file=uri, line=child.sourceline),
                                    child_declaration_index=declaration_index,
                                    parent_declaration_index=parent_declaration_index,
                                    transforms_value=any(key in child.attrib for key in _VALUE_TRANSFORMS),
                                )
                            )
                declarations.append(
                    Declaration(
                        name=name,
                        location=location,
                        source=source,
                        targets=targets,
                        dynamic_count=count is not None and not count.isdecimal(),
                        parent_name=parent_name,
                        parent_location=OverviewLocation(file=uri, line=parent.sourceline)
                        if parent is not None
                        else None,
                        declaration_id=declaration_id,
                        parent_declaration_id=parent_declaration_id,
                        declaration_index=declaration_index,
                        parent_declaration_index=parent_declaration_index,
                        fields=fields,
                        field_diagnostics=field_diagnostics,
                    )
                )
        return ModelFacts(
            files=tuple(self._documents),
            clients=clients,
            declarations=tuple(declarations),
            name_counts=MappingProxyType(name_counts),
            diagnostics=diagnostics,
            acceptance=acceptance_facts(acceptance, field_product=product if scope.references else None),
            opaque_locations=tuple(opaque_locations),
            include_sites=MappingProxyType(include_sites),
            include_site_counts=MappingProxyType(dict(self._site_counts)),
            scope=scope,
            parent_usages=tuple(parent_usages),
        )
