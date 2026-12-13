# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Load bounded include occurrences through the active DSL resource reader."""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import BoundedPolicyRefusal
from datamimic_ce.authoring.domain.include_sites import IncludeSite, include_sites
from datamimic_ce.engine.dsl.parsers.input.resource import read_resource_bytes
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_source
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
    descriptor_dir = entry_path.parent
    graph: dict[etree._Element, IncludedStep] = {}
    active = [os.path.abspath(entry_path)]
    total = 0
    attempts = 0

    def location(site: IncludeSite, chain: tuple[str, ...]) -> DescriptorLocation:
        root_name = logical_entry or get_descriptor_name() or entry_path.name
        return DescriptorLocation(
            EL_INCLUDE,
            attribute="uri",
            descriptor_path=chain[-1] if chain else root_name,
            line=site.node.sourceline,
            include_chain=(root_name, *chain[:-1]) if chain else (),
        )

    def visit(document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal attempts
        if document.tag != EL_SETUP:
            raise BoundedPolicyRefusal("XML include must contain a setup descriptor")
        for site in include_sites(document):
            if collect_failure is not None:
                attempts += 1
                if attempts > _MAX_INCLUDE_STEPS:
                    raise IncludeBudgetExceeded(
                        "XML include dependency graph exceeds bounded limits", location=location(site, chain)
                    )
            try:
                visit_include(site, document, chain)
            except IncludeBudgetExceeded:
                raise
            except (OSError, ValueError) as error:
                if collect_failure is None:
                    raise
                collect_failure(error)

    def visit_include(site: IncludeSite, document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal total
        node, uri = site.node, site.uri
        if defer_dynamic and EXPRESSION_START in uri:
            return  # the bounded child checks the step selected by the runtime
        if node.getparent() is not document:
            raise BoundedPolicyRefusal(
                "Bounded XML includes require literal setup-level workspace paths",
                location=location(site, chain),
                remediation="This include is inside a statement, where Runtime can invoke it per row. "
                "Bounded proof cannot attribute that include's products to the enclosing invocation.",
            )
        path = site.literal_path
        if path is None:
            raise BoundedPolicyRefusal(
                "Bounded XML includes require literal setup-level workspace paths", location=location(site, chain)
            )
        if len(node):
            raise BoundedPolicyRefusal(
                "Bounded XML includes require a uri without an inline setup", location=location(site, chain)
            )
        try:
            suffix = IncludeSuffix(path.suffix)
        except ValueError:
            raise BoundedPolicyRefusal(
                "Unsupported bounded include dependency type", location=location(site, chain)
            ) from None
        dependency = descriptor_dir / uri
        try:
            data = read_resource_bytes(dependency)
        except FileNotFoundError as error:
            raise include_error(
                code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                uri=dependency.name,
                location=location(site, chain),
            ) from error
        total += len(data)
        if total > _MAX_INCLUDE_GRAPH_BYTES:
            raise IncludeBudgetExceeded(
                "XML include dependency graph exceeds the aggregate byte budget", location=location(site, chain)
            )
        if suffix is IncludeSuffix.XML:
            identity = os.path.abspath(dependency)
            if identity in active or len(active) >= 64 or len(graph) >= _MAX_INCLUDE_STEPS:
                raise BoundedPolicyRefusal(
                    "XML include dependency graph is cyclic or exceeds bounded limits", location=location(site, chain)
                )
            try:
                child = parse_xml_source(data)
                if collect_failure is not None:
                    # Analysis consumes UTF-8 text. Runtime parses bytes using the XML declaration.
                    text = data.decode("utf-8")
                    if not re.fullmatch(r"UTF-?8", child.getroottree().docinfo.encoding.upper()):
                        child = parse_xml_source(text)
            except (etree.XMLSyntaxError, DTDForbiddenError) as error:
                raise InvalidIncludedXml((*chain, uri), error) from error
            if child.tag != EL_SETUP:
                raise BoundedPolicyRefusal(
                    "XML include must contain a setup descriptor", location=location(site, chain)
                )
            graph[node] = IncludedStep(uri, data, child, chain)
            active.append(identity)
            try:
                visit(child, (*chain, uri))
            finally:
                active.pop()

    visit(entry, ())
    return graph
