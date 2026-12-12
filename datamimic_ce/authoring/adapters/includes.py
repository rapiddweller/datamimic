# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Load bounded include occurrences through the active DSL resource reader."""

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from datamimic_ce.authoring.adapters.bounded_execution_policy import BoundedPolicyRefusal
from datamimic_ce.authoring.domain.include_sites import IncludeSite, include_sites
from datamimic_ce.engine.dsl.parsers.input.resource import read_resource_bytes
from datamimic_ce.engine.dsl.parsers.input.xml import DTDForbiddenError, parse_xml_source
from datamimic_ce.engine.dsl.vocabulary.constants.element_constants import EL_INCLUDE, EL_SETUP
from datamimic_ce.errors import DescriptorLocation, IssueCode, get_descriptor_name, include_error


@dataclass(frozen=True, slots=True)
class IncludedStep:
    uri: str
    data: bytes
    root: etree._Element
    chain: tuple[str, ...]


class IncludeBudgetExceeded(BoundedPolicyRefusal):
    """The include graph's aggregate bytes exceed the budget."""


class InvalidIncludedXml(ValueError):
    def __init__(self, chain: tuple[str, ...], error: etree.XMLSyntaxError | DTDForbiddenError) -> None:
        ValueError.__init__(self, "Included step is not well-formed XML")
        self.chain = chain
        self.position = error.position if isinstance(error, etree.XMLSyntaxError) else (None, None)


# Aggregate bytes one include graph may read; Build walks it in the authoring process, not in the bounded child.
_MAX_INCLUDE_GRAPH_BYTES = 64 * 1024 * 1024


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
    Nested paths use the entry directory. Properties count toward the budget only.
    """
    descriptor_dir = entry_path.parent
    graph: dict[etree._Element, IncludedStep] = {}
    active = [os.path.abspath(entry_path)]
    visited = 0
    total = 0
    attempts = 0

    def visit(document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal attempts
        if document.tag != EL_SETUP:
            raise BoundedPolicyRefusal("XML include must contain a setup descriptor")
        for site in include_sites(document):
            if collect_failure is not None:
                attempts += 1
                if attempts > 2000:
                    raise IncludeBudgetExceeded("XML include dependency graph exceeds bounded limits")
            try:
                visit_include(site, document, chain)
            except IncludeBudgetExceeded:
                raise
            except (OSError, ValueError) as error:
                if collect_failure is None:
                    raise
                collect_failure(error)

    def visit_include(site: IncludeSite, document: etree._Element, chain: tuple[str, ...]) -> None:
        nonlocal visited, total
        node, uri = site.node, site.uri
        if defer_dynamic and "{" in uri:
            return  # the bounded child checks the step selected by the runtime
        if node.getparent() is not document:
            root_name = logical_entry or get_descriptor_name() or entry_path.name
            raise BoundedPolicyRefusal(
                "Bounded XML includes require literal setup-level workspace paths",
                location=DescriptorLocation(
                    EL_INCLUDE,
                    attribute="uri",
                    descriptor_path=chain[-1] if chain else root_name,
                    line=node.sourceline,
                    include_chain=(root_name, *chain[:-1]) if chain else (),
                ),
                remediation="This include is inside a statement, where Runtime can invoke it per row. "
                "Bounded proof cannot attribute that include's products to the enclosing invocation.",
            )
        path = site.literal_path
        if path is None:
            raise BoundedPolicyRefusal("Bounded XML includes require literal setup-level workspace paths")
        if len(node):
            raise BoundedPolicyRefusal("Bounded XML includes require a uri without an inline setup")
        if path.suffix not in {".xml", ".properties"}:
            raise BoundedPolicyRefusal("Unsupported bounded include dependency type")
        dependency = descriptor_dir / uri
        try:
            data = read_resource_bytes(dependency)
        except FileNotFoundError as error:
            root = logical_entry or get_descriptor_name() or entry_path.name
            raise include_error(
                code=IssueCode.INCLUDE_FILE_NOT_FOUND,
                uri=dependency.name,
                location=DescriptorLocation(
                    EL_INCLUDE,
                    attribute="uri",
                    descriptor_path=chain[-1] if chain else root,
                    line=node.sourceline,
                    include_chain=(root, *chain[:-1]) if chain else (),
                ),
            ) from error
        total += len(data)
        if total > _MAX_INCLUDE_GRAPH_BYTES:
            raise IncludeBudgetExceeded("XML include dependency graph exceeds the aggregate byte budget")
        if path.suffix == ".xml":
            visited += 1
            if visited > 2000 and collect_failure is not None:
                raise IncludeBudgetExceeded("XML include dependency graph exceeds bounded limits")
            identity = os.path.abspath(dependency)
            if identity in active or len(active) >= 64 or visited > 2000:
                raise BoundedPolicyRefusal("XML include dependency graph is cyclic or exceeds bounded limits")
            try:
                child = parse_xml_source(data)
                if collect_failure is not None:
                    # Analysis consumes UTF-8 text. Runtime parses bytes using the XML declaration.
                    text = data.decode("utf-8")
                    if child.getroottree().docinfo.encoding.upper() not in {"UTF-8", "UTF8"}:
                        child = parse_xml_source(text)
            except (etree.XMLSyntaxError, DTDForbiddenError) as error:
                raise InvalidIncludedXml((*chain, uri), error) from error
            if child.tag != EL_SETUP:
                raise BoundedPolicyRefusal("XML include must contain a setup descriptor")
            graph[node] = IncludedStep(uri, data, child, chain)
            active.append(identity)
            try:
                visit(child, (*chain, uri))
            finally:
                active.pop()

    visit(entry, ())
    return graph
