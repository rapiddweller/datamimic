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
from datamimic_ce.authoring.domain.field_impact import (
    ExecuteScriptSite,
    ExecuteScriptStatus,
    ImpactFacts,
    MemstoreEdge,
    PropertyIncludeSite,
    PythonScriptFile,
    XmlExpressionSite,
)
from datamimic_ce.authoring.domain.field_references import FieldPath
from datamimic_ce.authoring.domain.include_sites import PROPERTY_SUFFIX, include_sites, portable_file
from datamimic_ce.authoring.domain.model_facts import (
    Declaration,
    InspectionScope,
    ModelFacts,
    ParentFieldUsage,
    declared_name,
)
from datamimic_ce.authoring.domain.model_overview import (
    SOURCE_COLUMN_KIND,
    EndpointKind,
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLocation,
)
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.authoring.domain.script_semantics import ScriptScope, exact_scope_field_reference
from datamimic_ce.engine.dsl.api import (
    EL_ELEMENT,
    EL_EXECUTE,
    EL_FIELD,
    EL_MEMSTORE,
    EL_REFERENCE,
    EL_SETUP,
    EL_VARIABLE,
)
from datamimic_ce.engine.dsl.parsers.input import DTDForbiddenError, parse_property_lines, parse_xml_source
from datamimic_ce.engine.dsl.targets import parse_export_targets, resolve_target_client, split_targets
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import ATTR_CONVERTER, ATTR_GENERATOR
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import DATABASE_TAGS, GENERATE_TAGS, KEY_TAGS

_FIELD_TAGS = frozenset({*KEY_TAGS, "attribute", "reference", "nestedKey", "array", "list"})
_MAX_INCLUDE_SITES = 20


def property_keys(content: bytes) -> frozenset[str]:
    return frozenset(parse_property_lines(content.decode("utf-8").splitlines()))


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
        if operation is not None and value not in clients:
            return OverviewEndpoint(kind=EndpointKind.UNKNOWN)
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


def _field_node(
    node: etree._Element, name: str | None, kind: str, prefix: tuple[str, ...], uri: str, revision: str | None
) -> OverviewField | OverviewDiagnostic:
    location = OverviewLocation(file=uri, line=node.sourceline)
    if not name:
        return OverviewDiagnostic(code="unknown_field_name", location=location)
    return OverviewField(
        name=name,
        kind=kind,
        path=(*prefix, name),
        location=location,
        field_id=_identity(revision, uri, node) if revision else None,
    )


def _walk_fields(
    parent: etree._Element, prefix: FieldPath, uri: str, revision: str | None
) -> Iterator[tuple[etree._Element, OverviewField | OverviewDiagnostic]]:
    for child in parent:
        if not isinstance(child.tag, str) or child.tag in GENERATE_TAGS:
            continue
        if child.tag == EL_ELEMENT:
            yield (
                child,
                OverviewDiagnostic(
                    code="unresolved_field_shape", location=OverviewLocation(file=uri, line=child.sourceline)
                ),
            )
            continue
        # A composite reference writes literal mapping targets, not the reference label.
        if child.tag == EL_REFERENCE and any(grandchild.tag == EL_FIELD for grandchild in child):
            yield from (
                (mapping, _field_node(mapping, mapping.get("target"), EL_REFERENCE, prefix, uri, revision))
                for mapping in child.iterchildren(EL_FIELD)
            )
            continue
        path = prefix
        if child.tag in _FIELD_TAGS:
            item = _field_node(child, declared_name(child.get("name")), child.tag, prefix, uri, revision)
            yield child, item
            if isinstance(item, OverviewField):
                path = item.path
        yield from _walk_fields(child, path, uri, revision)


def _fields(
    node: etree._Element,
    name: str,
    source: OverviewEndpoint,
    location: OverviewLocation,
    revision: str | None,
    field_paths: dict[etree._Element, FieldPath] | None,
) -> tuple[tuple[OverviewField, ...], tuple[OverviewDiagnostic, ...]]:
    uri = location.file
    fields: list[OverviewField] = []
    diagnostics: list[OverviewDiagnostic] = []

    for element, item in _walk_fields(node, (name,), uri, revision):
        if isinstance(item, OverviewField):
            fields.append(item)
            if field_paths is not None:
                field_paths[element] = item.path
        else:
            diagnostics.append(item)
    columns = node.get("columns")
    if source.kind != EndpointKind.FILE or not columns:
        return tuple(fields), tuple(diagnostics)
    existing = {field.path for field in fields}
    for raw_column in columns.split(","):
        column = declared_name(raw_column.strip())
        if column is None:
            diagnostics.append(OverviewDiagnostic(code="unknown_field_name", location=location))
        elif (name, column) not in existing:
            fields.append(
                OverviewField(
                    name=column,
                    kind=SOURCE_COLUMN_KIND,
                    path=(name, column),
                    location=location,
                    field_id=_identity(revision, uri, node, column) if revision else None,
                )
            )
            existing.add((name, column))

    return tuple(fields), tuple(diagnostics)


def _include_site(uri: str, node: etree._Element, revision: str) -> OverviewIncludeSite:
    parent = next((a for a in node.iterancestors() if a.tag in GENERATE_TAGS), None)
    return OverviewIncludeSite(
        location=OverviewLocation(file=uri, line=node.sourceline),
        include_site_id=_identity(revision, uri, node),
        enclosing_product_id=_identity(revision, uri, parent) if parent is not None else None,
    )


def _parent_usages(node: etree._Element, declaration: Declaration, revision: str | None) -> Iterator[ParentFieldUsage]:
    if declaration.name is None or declaration.parent_name is None:
        return
    uri = declaration.location.file
    for child in node.iterchildren(*KEY_TAGS):
        child_name = declared_name(child.get("name"))
        parent_field = _parent_copy(child)
        if child_name is None or parent_field is None:
            continue
        yield ParentFieldUsage(
            child_product=declaration.name,
            child_field=child_name,
            child_declaration_id=declaration.declaration_id,
            child_field_id=_identity(revision, uri, child) if revision else None,
            parent_product=declaration.parent_name,
            parent_field=parent_field,
            parent_declaration_id=declaration.parent_declaration_id,
            location=OverviewLocation(file=uri, line=child.sourceline),
            child_declaration_index=declaration.declaration_index,
            parent_declaration_index=declaration.parent_declaration_index,
            transforms_value=any(key in child.attrib for key in _VALUE_TRANSFORMS),
        )


def _declaration(
    node: etree._Element,
    uri: str,
    indexes: dict[etree._Element, int],
    *,
    field_paths: dict[etree._Element, FieldPath] | None,
    scope: InspectionScope,
    revision: str | None,
    clients: frozenset[str],
    exporters: frozenset[str],
) -> Declaration:
    product = scope.product
    name = declared_name(node.get("name"))
    location = OverviewLocation(file=uri, line=node.sourceline)
    source = _endpoint(node.get("source"), clients, exporters, target=False)
    targets = tuple(_endpoint(part, clients, exporters, target=True) for part in split_targets(node.get("target")))
    parent = next((a for a in node.iterancestors() if a.tag in GENERATE_TAGS), None)
    count = node.get("count")
    fields = None
    field_diagnostics: tuple[OverviewDiagnostic, ...] = ()
    if name is not None and (product == name or scope.relationships or scope.lineage):
        fields, field_diagnostics = _fields(node, name, source, location, revision, field_paths)
    parent_name = declared_name(parent.get("name")) if parent is not None else None
    declaration_id = (
        _identity(revision, uri, node)
        if revision and (product is None or product == name or scope.relationships or scope.lineage)
        else None
    )
    parent_declaration_id = _identity(revision, uri, parent) if revision and parent is not None else None
    parent_declaration_index = indexes[parent] if parent is not None else None
    return Declaration(
        name=name,
        location=location,
        source=source,
        targets=targets,
        dynamic_count=count is not None and not count.isdecimal(),
        parent_name=parent_name,
        parent_location=OverviewLocation(file=uri, line=parent.sourceline) if parent is not None else None,
        declaration_id=declaration_id,
        parent_declaration_id=parent_declaration_id,
        declaration_index=indexes[node],
        parent_declaration_index=parent_declaration_index,
        fields=fields,
        field_diagnostics=field_diagnostics,
    )


_EXPRESSION_ATTRIBUTES = ("script", "condition", "where", "count")
_DYNAMIC_URI_MARKS = frozenset("{}$")
_PYTHON_SUFFIX = ".py"


def _collect_xml_expressions(
    node: etree._Element, owner: Declaration, field_path: FieldPath | None
) -> Iterator[XmlExpressionSite]:
    if not isinstance(node.tag, str):
        return
    element_name = declared_name(node.get("name"))
    for attribute in _EXPRESSION_ATTRIBUTES:
        expression = node.get(attribute)
        if expression is not None:
            yield XmlExpressionSite(
                file=owner.location.file,
                line=node.sourceline,
                product=owner.name,
                declaration_index=owner.declaration_index,
                field_path=field_path,
                element_tag=node.tag,
                name=element_name,
                attribute=attribute,
                expression=expression,
            )


def _walk_product_expressions(
    node: etree._Element,
    owner: Declaration,
    field_paths: dict[etree._Element, FieldPath],
    memstore_ids: frozenset[str],
    edges: list[MemstoreEdge],
    expressions: list[XmlExpressionSite],
) -> None:
    """Collect expressions and memstore variable reads owned by one generate block."""
    expressions.extend(_collect_xml_expressions(node, owner, field_paths.get(node)))
    for child in node:
        if not isinstance(child.tag, str) or child.tag in GENERATE_TAGS:
            continue
        if child.tag == EL_VARIABLE and owner.name is not None:
            source = child.get("source")
            source_entity = declared_name(child.get("sourceEntity"))
            if source is not None and source in memstore_ids and source_entity is not None:
                edges.append(
                    MemstoreEdge(
                        consumer_product=owner.name,
                        source_entity=source_entity,
                        client_id=source,
                        location=OverviewLocation(file=owner.location.file, line=child.sourceline),
                        variable_name=declared_name(child.get("name")),
                    )
                )
        _walk_product_expressions(child, owner, field_paths, memstore_ids, edges, expressions)


def _classify_execute_site(uri_file: str, node: etree._Element) -> ExecuteScriptSite:
    raw_uri = node.get("uri", "")
    if not _DYNAMIC_URI_MARKS.isdisjoint(raw_uri):
        return ExecuteScriptSite(file=uri_file, line=node.sourceline, uri=raw_uri, status=ExecuteScriptStatus.DYNAMIC)
    path = PurePosixPath(raw_uri)
    if path.suffix.lower() != _PYTHON_SUFFIX:
        return ExecuteScriptSite(file=uri_file, line=node.sourceline, uri=raw_uri, status=ExecuteScriptStatus.OPAQUE)
    if portable_file(path):
        return ExecuteScriptSite(
            file=uri_file,
            line=node.sourceline,
            uri=raw_uri,
            status=ExecuteScriptStatus.PORTABLE,
            resolved_path=path.as_posix(),
        )
    return ExecuteScriptSite(file=uri_file, line=node.sourceline, uri=raw_uri, status=ExecuteScriptStatus.NON_PORTABLE)


@dataclass(slots=True)
class StaticDescriptors:
    """Hold only the current inspection's syntax until all include and Acceptance digests are known."""

    scope: InspectionScope
    _properties: list[PropertyIncludeSite] = field(default_factory=list, init=False)
    _executions: list[ExecuteScriptSite] = field(default_factory=list, init=False)
    _documents: dict[str, etree._Element] = field(default_factory=dict, init=False)
    _sites: dict[str, list[tuple[str, etree._Element]]] = field(default_factory=dict, init=False)
    _site_counts: Counter[str] = field(default_factory=Counter, init=False)

    def add(self, uri: str, xml: str) -> Iterator[PurePosixPath | OverviewDiagnostic]:
        """Parse once and return the lexical include stream in document order."""
        try:
            root = parse_xml_source(xml)
        except (etree.XMLSyntaxError, DTDForbiddenError) as exc:
            raise ValueError("Invalid descriptor") from exc
        self._documents[uri] = root
        if self.scope.collect_expressions:
            self._executions.extend(_classify_execute_site(uri, node) for node in root.iter(EL_EXECUTE))
        return self._includes(uri, root)

    def _includes(self, uri: str, root: etree._Element) -> Iterator[PurePosixPath | OverviewDiagnostic]:
        if root.tag != EL_SETUP:
            yield OverviewDiagnostic(code="unknown_descriptor_root", location=OverviewLocation(file=uri))
        for site in include_sites(root):
            include = site.node
            child = site.inspection_path
            if child is None:
                path = site.literal_path
                if self.scope.lineage and path is not None and path.suffix == PROPERTY_SUFFIX and portable_file(path):
                    self._properties.append(
                        PropertyIncludeSite(site.uri, OverviewLocation(file=uri, line=include.sourceline))
                    )
                    continue
                yield OverviewDiagnostic(
                    code="unknown_include", location=OverviewLocation(file=uri, line=include.sourceline)
                )
                continue
            if self.scope.identify:
                child_uri = child.as_posix()
                self._site_counts[child_uri] += 1
                if self._site_counts[child_uri] <= _MAX_INCLUDE_SITES:
                    self._sites.setdefault(child_uri, []).append((uri, include))
            yield child

    def _opaque_locations(self) -> Iterator[OverviewLocation]:
        for uri, root in self._documents.items():
            for node in root.iter():
                if _opaque(node):
                    yield OverviewLocation(file=uri, line=node.sourceline)
                    break

    def execute_python_paths(self) -> tuple[PurePosixPath, ...]:
        """Return unique portable ``.py`` paths referenced by ``<execute uri='...'/>`` in document order."""
        return tuple(
            dict.fromkeys(
                PurePosixPath(site.resolved_path) for site in self._executions if site.resolved_path is not None
            )
        )

    def property_include_sites(self) -> Iterator[PropertyIncludeSite]:
        yield from self._properties

    def resolve(
        self,
        exporters: frozenset[str],
        *,
        revision: str | None,
        acceptance: BuildRequestV5 | None,
        diagnostics: tuple[OverviewDiagnostic, ...],
        python_scripts: tuple[PythonScriptFile, ...] = (),
        property_includes: tuple[PropertyIncludeSite, ...] = (),
    ) -> ModelFacts:
        scope = self.scope
        resolved_include_sites = {}
        if revision:
            resolved_include_sites = {
                included_uri: tuple(_include_site(uri, node, revision) for uri, node in nodes)
                for included_uri, nodes in self._sites.items()
            }
        collect_usages = scope.references or scope.relationships
        memstore_ids = (
            frozenset(
                identifier
                for root in self._documents.values()
                for node in root.iter(EL_MEMSTORE)
                if (identifier := declared_name(node.get("id"))) is not None
            )
            if scope.collect_expressions
            else frozenset()
        )
        clients = frozenset(
            identifier
            for root in self._documents.values()
            for node in root.iter("memstore", *DATABASE_TAGS)
            if (identifier := declared_name(node.get("id"))) is not None
        )
        declarations: list[Declaration] = []
        parent_usages: list[ParentFieldUsage] = []
        memstore_edges: list[MemstoreEdge] = []
        xml_expressions: list[XmlExpressionSite] = []
        name_counts: Counter[str] = Counter()
        indexes: dict[etree._Element, int] = {}
        for uri, root in self._documents.items():
            for node in root.iter(*GENERATE_TAGS):
                indexes[node] = len(declarations)
                field_paths: dict[etree._Element, FieldPath] | None = {} if scope.collect_expressions else None
                item = _declaration(
                    node,
                    uri,
                    indexes,
                    field_paths=field_paths,
                    scope=scope,
                    revision=revision,
                    clients=clients,
                    exporters=exporters,
                )
                declarations.append(item)
                if item.name is not None:
                    name_counts[item.name] += 1
                if collect_usages:
                    parent_usages.extend(_parent_usages(node, item, revision))
                if field_paths is not None:
                    if item.name is not None:
                        source = node.get("source")
                        source_entity = declared_name(node.get("sourceEntity"))
                        if source is not None and source in memstore_ids and source_entity is not None:
                            memstore_edges.append(
                                MemstoreEdge(
                                    consumer_product=item.name,
                                    source_entity=source_entity,
                                    client_id=source,
                                    location=item.location,
                                )
                            )
                    _walk_product_expressions(node, item, field_paths, memstore_ids, memstore_edges, xml_expressions)
        impact_facts = (
            ImpactFacts(
                memstore_edges=tuple(memstore_edges),
                xml_expressions=tuple(xml_expressions),
                execute_sites=tuple(self._executions),
                python_scripts=python_scripts,
                property_includes=property_includes,
            )
            if scope.collect_expressions
            else None
        )
        return ModelFacts(
            files=tuple(self._documents),
            clients=clients,
            declarations=tuple(declarations),
            name_counts=MappingProxyType(name_counts),
            diagnostics=diagnostics,
            acceptance=acceptance_facts(
                acceptance,
                field_product=scope.product if scope.references else None,
                collect_row_conditions=scope.impact,
            ),
            opaque_locations=tuple(self._opaque_locations()) if collect_usages else (),
            include_sites=MappingProxyType(resolved_include_sites),
            include_site_counts=MappingProxyType(dict(self._site_counts)),
            scope=scope,
            parent_usages=tuple(parent_usages),
            impact_facts=impact_facts,
        )
