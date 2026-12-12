# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve static facts from in-memory DSL declarations without workspace or runtime access."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import PurePosixPath
from types import MappingProxyType

from lxml import etree

from datamimic_ce.authoring.domain.acceptance_references import acceptance_facts
from datamimic_ce.authoring.domain.model_facts import Declaration, InspectionScope, ModelFacts, declared_name
from datamimic_ce.authoring.domain.model_overview import (
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLocation,
)
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.engine.dsl.api import (
    EL_ELEMENT,
    EL_FIELD,
    EL_GENERATE,
    EL_ITERATE,
    EL_REFERENCE,
    DTDForbiddenError,
    ExportOperation,
    parse_xml_source,
    split_targets,
)
from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string

_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_PRODUCT_TAGS = (EL_GENERATE, EL_ITERATE)
_FIELD_TAGS = frozenset({"id", "key", "attribute", "reference", "nestedKey", "array", "list"})
_MAX_INCLUDE_SITES = 20


def _endpoint(
    value: str | None, clients: frozenset[str], exporters: frozenset[str], *, target: bool
) -> OverviewEndpoint:
    if value is None:
        return OverviewEndpoint(kind="none")
    if any(c in value for c in "{}$"):
        return OverviewEndpoint(kind="dynamic")
    if target and "(" in value:
        try:
            calls = parse_function_string(value)
        except (ValueError, RecursionError):
            return OverviewEndpoint(kind="unknown")
        if len(calls) != 1 or not isinstance(calls[0]["function_name"], str):
            return OverviewEndpoint(kind="unknown")
        value = calls[0]["function_name"]
    if target and (operation := ExportOperation.from_target(value)) is not None:
        client, _ = operation
        return OverviewEndpoint(kind="client", value=client) if client in clients else OverviewEndpoint(kind="unknown")
    if value in clients:
        return OverviewEndpoint(kind="client", value=value)
    if target and value in exporters:
        return OverviewEndpoint(kind="exporter", value=value)
    path = PurePosixPath(value)
    if (
        not target
        and not path.is_absolute()
        and path.parts
        and bool(path.suffix)
        and ":" not in value
        and "\\" not in value
        and all(_PATH_COMPONENT.fullmatch(part) and part not in {".", ".."} for part in path.parts)
    ):
        return OverviewEndpoint(kind="file", value=value)
    return OverviewEndpoint(kind="unknown")


def _opaque(node: etree._Element) -> bool:
    return (
        node.tag == "execute"
        or (node.tag == "variable" and "source" in node.attrib)
        or any(
            key in node.attrib
            for key in (
                "script",
                "condition",
                "where",
                "string",
                "defaultValue",
                "sourceScripted",
                "selector",
                "iterationSelector",
            )
        )
        or any("(" in node.get(key, "") for key in ("generator", "converter"))
        or any("{" in value or "}" in value for value in node.attrib.values())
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
            if not isinstance(child.tag, str) or child.tag in _PRODUCT_TAGS:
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
    if source.kind == "file" and node.get("columns"):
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
        if root.tag != "setup":
            yield OverviewDiagnostic(code="unknown_descriptor_root", location=OverviewLocation(file=uri))
        for include in root.iter("include"):
            raw = include.get("uri", "")
            # Resolve only literal XML descriptors. Never open properties or data resources.
            child = PurePosixPath(raw)
            if (
                not raw
                or any(c in raw for c in "{}$\\:")
                or child.is_absolute()
                or ".." in child.parts
                or child.suffix.lower() != ".xml"
                or any(not _PATH_COMPONENT.fullmatch(part) for part in child.parts)
            ):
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
                    parent = next((a for a in node.iterancestors() if a.tag in _PRODUCT_TAGS), None)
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
            for node in root.iter("memstore", "database", "mongodb")
            if (identifier := declared_name(node.get("id"))) is not None
        )
        opaque_locations: list[OverviewLocation] = []
        if scope.references:
            for uri, root in self._documents.items():
                for node in root.iter():
                    if _opaque(node):
                        opaque_locations.append(OverviewLocation(file=uri, line=node.sourceline))
                        break

        declarations: list[Declaration] = []
        name_counts: Counter[str] = Counter()
        for uri, root in self._documents.items():
            for node in root.iter(*_PRODUCT_TAGS):
                name = declared_name(node.get("name"))
                location = OverviewLocation(file=uri, line=node.sourceline)
                source = _endpoint(node.get("source"), clients, exporters, target=False)
                targets = tuple(
                    _endpoint(part, clients, exporters, target=True) for part in split_targets(node.get("target"))
                )
                parent = next((a for a in node.iterancestors() if a.tag in _PRODUCT_TAGS), None)
                count = node.get("count")
                fields = None
                field_diagnostics: tuple[OverviewDiagnostic, ...] = ()
                if name is not None:
                    name_counts[name] += 1
                    if product == name:
                        fields, field_diagnostics = _fields(node, name, source, location, revision)
                declarations.append(
                    Declaration(
                        name=name,
                        location=location,
                        source=source,
                        targets=targets,
                        dynamic_count=count is not None and not count.isdecimal(),
                        parent_name=declared_name(parent.get("name")) if parent is not None else None,
                        parent_location=OverviewLocation(file=uri, line=parent.sourceline)
                        if parent is not None
                        else None,
                        declaration_id=_identity(revision, uri, node)
                        if revision and (product is None or product == name)
                        else None,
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
        )
