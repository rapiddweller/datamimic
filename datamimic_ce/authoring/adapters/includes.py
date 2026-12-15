# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Load bounded include occurrences through the active DSL resource reader."""

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import BoundedPolicyRefusal
from datamimic_ce.authoring.domain.include_sites import IncludeSite, include_sites
from datamimic_ce.engine.dsl.parsers.input import (
    DTDForbiddenError,
    parse_xml_source,
    read_resource_bytes,
    resource_reader_scope,
)
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_INCLUDE, EL_SETUP
from datamimic_ce.errors import DescriptorLocation, IssueCode, get_descriptor_name, include_error

EXPRESSION_START = "{"


class IncludeSuffix(StrEnum):
    XML = ".xml"
    PROPERTIES = ".properties"


@dataclass(frozen=True, slots=True)
class IncludedStep:
    uri: str
    data: bytes
    root: etree._Element
    chain: tuple[str, ...]


class IncludeBudgetExceeded(BoundedPolicyRefusal):
    """The graph exceeds the byte or attempt limit. Stop even when collecting failures."""


class InvalidIncludedXml(ValueError):
    def __init__(self, chain: tuple[str, ...], error: etree.XMLSyntaxError | DTDForbiddenError) -> None:
        ValueError.__init__(self, "Included step is not well-formed XML")
        self.chain = chain
        self.position = error.position if isinstance(error, etree.XMLSyntaxError) else (None, None)


# Aggregate bytes one include graph may read; Build walks it in the authoring process, not in the bounded child.
_MAX_INCLUDE_GRAPH_BYTES = 64 * 1024 * 1024
_MAX_INCLUDE_STEPS = 2_000


@contextmanager
def project_inputs(reader: Callable[[Path], bytes]) -> Iterator[None]:
    """Reuse property bytes across the graph walk, compilation and analysis of one project.

    Each include still counts towards the graph budget. XML occurrences own separate
    trees. Profiles and other reads beyond the retention budget pass through.
    """
    properties: dict[Path, bytes] = {}
    remaining = _MAX_INCLUDE_GRAPH_BYTES

    def read(path: Path) -> bytes:
        nonlocal remaining
        if path.suffix != IncludeSuffix.PROPERTIES:
            return reader(path)
        if path in properties:
            return properties[path]
        data = reader(path)
        if len(data) <= remaining and len(properties) < _MAX_INCLUDE_STEPS:
            properties[path] = data
            remaining -= len(data)
        return data

    with resource_reader_scope(read):
        yield


def literal_include_graph(
    entry: etree._Element,
    entry_path: Path,
    *,
    logical_entry: str | None = None,
    defer_dynamic: bool = False,
    collect_failure: Callable[[Exception], None] | None = None,
) -> dict[etree._Element, IncludedStep]:
    """Index each accepted XML invocation by its exact include node in depth-first order.
    A rejected edge is absent even when its URI is valid elsewhere. Repeated calls
    have independent trees and count separately toward the file and byte limits.
    Nested paths use the entry directory. Analysis bounds all attempts, including
    properties and failed reads. Strict traversal bounds XML steps. Both limit bytes.
    """
    walk = _IncludeWalk(entry_path, logical_entry, defer_dynamic, collect_failure)
    walk.visit(entry, ())
    return walk.graph


@dataclass
class _IncludeWalk:
    """Track recursion separately from the graph: siblings may include the same file."""

    entry_path: Path
    logical_entry: str | None
    defer_dynamic: bool
    collect_failure: Callable[[Exception], None] | None
    graph: dict[etree._Element, IncludedStep] = field(default_factory=dict, init=False)
    active: list[str] = field(default_factory=list, init=False)
    total: int = field(default=0, init=False)
    attempts: int = field(default=0, init=False)

    def __post_init__(self) -> None:
        self.active.append(os.path.abspath(self.entry_path))

    def location(self, site: IncludeSite, chain: tuple[str, ...]) -> DescriptorLocation:
        root_name = self.logical_entry or get_descriptor_name() or self.entry_path.name
        return DescriptorLocation(
            EL_INCLUDE,
            attribute="uri",
            descriptor_path=chain[-1] if chain else root_name,
            line=site.node.sourceline,
            include_chain=(root_name, *chain[:-1]) if chain else (),
        )

    def visit(self, document: etree._Element, chain: tuple[str, ...]) -> None:
        if document.tag != EL_SETUP:
            raise BoundedPolicyRefusal("XML include must contain a setup descriptor")
        for site in include_sites(document):
            if self.collect_failure is not None:
                self.attempts += 1
                if self.attempts > _MAX_INCLUDE_STEPS:
                    raise IncludeBudgetExceeded(
                        "XML include dependency graph exceeds bounded limits", location=self.location(site, chain)
                    )
            try:
                self._visit_include(site, document, chain)
            except IncludeBudgetExceeded:
                raise
            except (OSError, ValueError) as error:
                if self.collect_failure is None:
                    raise
                self.collect_failure(error)

    def _visit_include(self, site: IncludeSite, document: etree._Element, chain: tuple[str, ...]) -> None:
        node, uri = site.node, site.uri
        if self.defer_dynamic and EXPRESSION_START in uri:
            return
        location = self.location(site, chain)
        suffix = _include_suffix(site, document, location)
        dependency = self.entry_path.parent / uri
        data = self._read(dependency, location)
        if suffix is not IncludeSuffix.XML:
            return
        identity = os.path.abspath(dependency)
        if identity in self.active or len(self.active) >= 64 or len(self.graph) >= _MAX_INCLUDE_STEPS:
            raise BoundedPolicyRefusal(
                "XML include dependency graph is cyclic or exceeds bounded limits", location=location
            )
        child = _parse_step(data, (*chain, uri), location, analysis=self.collect_failure is not None)
        self.graph[node] = IncludedStep(uri, data, child, chain)
        self.active.append(identity)
        try:
            self.visit(child, (*chain, uri))
        finally:
            self.active.pop()

    def _read(self, dependency: Path, location: DescriptorLocation) -> bytes:
        try:
            data = read_resource_bytes(dependency)
        except FileNotFoundError as error:
            raise include_error(
                code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                uri=dependency.name,
                location=location,
            ) from error
        self.total += len(data)
        if self.total > _MAX_INCLUDE_GRAPH_BYTES:
            raise IncludeBudgetExceeded(
                "XML include dependency graph exceeds the aggregate byte budget", location=location
            )
        return data


def _include_suffix(site: IncludeSite, document: etree._Element, location: DescriptorLocation) -> IncludeSuffix:
    node = site.node
    if node.getparent() is not document:
        raise BoundedPolicyRefusal(
            "Bounded XML includes require literal setup-level workspace paths",
            location=location,
            remediation="This include is inside a statement, where Runtime can invoke it per row. "
            "Bounded proof cannot attribute that include's products to the enclosing invocation.",
        )
    path = site.literal_path
    if path is None:
        raise BoundedPolicyRefusal(
            "Bounded XML includes require literal setup-level workspace paths", location=location
        )
    if len(node):
        raise BoundedPolicyRefusal("Bounded XML includes require a uri without an inline setup", location=location)
    try:
        return IncludeSuffix(path.suffix)
    except ValueError:
        raise BoundedPolicyRefusal("Unsupported bounded include dependency type", location=location) from None


def _parse_step(data: bytes, chain: tuple[str, ...], location: DescriptorLocation, *, analysis: bool) -> etree._Element:
    try:
        child = parse_xml_source(data)
        if analysis:
            # Analysis consumes UTF-8 text. Runtime parses bytes using the XML declaration.
            text = data.decode("utf-8")
            if child.getroottree().docinfo.encoding.upper() not in {"UTF-8", "UTF8"}:
                child = parse_xml_source(text)
    except (etree.XMLSyntaxError, DTDForbiddenError) as error:
        raise InvalidIncludedXml(chain, error) from error
    if child.tag != EL_SETUP:
        raise BoundedPolicyRefusal("XML include must contain a setup descriptor", location=location)
    return child
