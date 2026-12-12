# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project a bounded, read-only view of authored declarations."""

from __future__ import annotations

import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from lxml import etree
from pydantic import ValidationError

from datamimic_ce.authoring.domain.common import MAX_AUTHORING_XML_LENGTH
from datamimic_ce.authoring.domain.expectations import (
    DeclaredSinkRowsSubject,
    PerParentRowsSubject,
    expectation_subjects,
)
from datamimic_ce.authoring.domain.model_overview import (
    ModelOverviewResult,
    OverviewCheck,
    OverviewDiagnostic,
    OverviewEndpoint,
    OverviewField,
    OverviewIncludeSite,
    OverviewLexicalNesting,
    OverviewLocation,
    OverviewProduct,
    OverviewRelationship,
    OverviewTopology,
)
from datamimic_ce.authoring.domain.proof import ForeignKeyRole
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.engine.dsl.api import (
    EL_ELEMENT,
    EL_FIELD,
    EL_GENERATE,
    EL_ITERATE,
    EL_REFERENCE,
    DTDForbiddenError,
    ExportOperation,
    is_property_reference,
    parse_xml_source,
    split_targets,
)
from datamimic_ce.engine.dsl.parsers.input.target import parse_function_string

if TYPE_CHECKING:
    from datamimic_ce.authoring.ports import ProjectFiles


_PATH_COMPONENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
_PRODUCT_TAGS = (EL_GENERATE, EL_ITERATE)
_FIELD_TAGS = frozenset({"id", "key", "attribute", "reference", "nestedKey", "array", "list"})
_MAX_FILES = 128
_MAX_SCOPED_DIAGNOSTICS = 100
_MAX_TOPOLOGY_LINKS = 20
_MAX_TOPOLOGY_LABEL_BYTES = 128


def _name(value: str | None) -> str | None:
    return value if value and not is_property_reference(value) else None


def _endpoint(value: str | None, clients: set[str], exporters: frozenset[str], *, target: bool) -> OverviewEndpoint:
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


def model_overview(
    files: ProjectFiles,
    exporters: frozenset[str],
    product: str | None = None,
    *,
    limit: int | None = None,
    offset: int = 0,
    topology: bool = False,
    topology_product: str | None = None,
    identify: bool = False,
    client: str | None = None,
    declaration_id: str | None = None,
    documents_out: list[tuple[str, etree._Element]] | None = None,
    acceptance_out: list[BuildRequestV5] | None = None,
) -> ModelOverviewResult:
    """Inspect only descriptor XML and optional acceptance metadata, without invoking validation or execution."""
    if limit is not None and (type(limit) is not int or not 1 <= limit <= 100):
        return ModelOverviewResult.from_input_error("limit must be an integer between 1 and 100")
    if type(offset) is not int or offset < 0:
        return ModelOverviewResult.from_input_error("offset must be a non-negative integer")
    if product is not None and (limit is not None or offset != 0):
        return ModelOverviewResult.from_input_error("product cannot be combined with limit or offset")
    if limit is None and offset != 0:
        return ModelOverviewResult.from_input_error("offset requires limit")

    if topology and (product is not None or limit is not None or offset != 0):
        return ModelOverviewResult.from_input_error("topology cannot be combined with product, limit or offset")

    if topology_product is not None and (not topology or not topology_product):
        return ModelOverviewResult.from_input_error("topology_product requires topology and a nonempty product name")
    if client is not None and (not client or topology or product is not None):
        return ModelOverviewResult.from_input_error(
            "client requires a nonempty ID and cannot be combined with topology or product"
        )
    identify = identify or declaration_id is not None
    if (identify and not (product or client)) or (declaration_id is not None and not product):
        return ModelOverviewResult.from_input_error(
            "identify requires product or client, and declaration_id requires product"
        )

    digests: list[tuple[str, str]] = []
    documents: list[tuple[str, etree._Element]] = []
    diagnostics: list[OverviewDiagnostic] = []
    seen: set[str] = set()
    include_nodes: dict[str, list[tuple[str, etree._Element]]] = {}
    include_site_counts: Counter[str] = Counter()

    def visit(path: PurePosixPath, active: frozenset[str]) -> None:
        uri = path.as_posix()
        if uri in active:
            diagnostics.append(OverviewDiagnostic(code="include_cycle", location=OverviewLocation(file=uri)))
            return
        if uri in seen:
            if not any(d.code == "repeated_include" for d in diagnostics):
                diagnostics.append(OverviewDiagnostic(code="repeated_include", location=OverviewLocation(file=uri)))
            return
        if len(seen) >= _MAX_FILES:
            diagnostics.append(OverviewDiagnostic(code="include_limit"))
            return
        seen.add(uri)
        try:
            data = files.read_project_file(path, max_bytes=MAX_AUTHORING_XML_LENGTH)
            if len(data) > MAX_AUTHORING_XML_LENGTH:
                raise ValueError("descriptor too large")
            root = parse_xml_source(data.decode("utf-8"))
        except (OSError, ValueError, UnicodeError, etree.XMLSyntaxError, DTDForbiddenError):
            diagnostics.append(OverviewDiagnostic(code="unreadable_descriptor", location=OverviewLocation(file=uri)))
            return
        if identify:
            digests.append((uri, sha256(data).hexdigest()))
        documents.append((uri, root))
        if root.tag != "setup":
            diagnostics.append(OverviewDiagnostic(code="unknown_descriptor_root", location=OverviewLocation(file=uri)))
        for include in root.iter("include"):
            raw = include.get("uri", "")
            # Resolve only literal XML descriptors. Never open properties or data resources.
            if not raw or any(c in raw for c in "{}$\\:") or raw.startswith("/"):
                diagnostics.append(
                    OverviewDiagnostic(
                        code="unknown_include", location=OverviewLocation(file=uri, line=include.sourceline)
                    )
                )
                continue
            child = PurePosixPath(raw)
            if (
                ".." in child.parts
                or child.suffix.lower() != ".xml"
                or any(not _PATH_COMPONENT.fullmatch(part) for part in child.parts)
            ):
                diagnostics.append(
                    OverviewDiagnostic(
                        code="unknown_include", location=OverviewLocation(file=uri, line=include.sourceline)
                    )
                )
                continue
            if identify:
                child_uri = child.as_posix()
                include_site_counts[child_uri] += 1
                if include_site_counts[child_uri] <= _MAX_TOPOLOGY_LINKS:
                    include_nodes.setdefault(child_uri, []).append((uri, include))
            visit(child, active | {uri})

    visit(PurePosixPath("datamimic.xml"), frozenset())
    if documents_out is not None:
        documents_out.extend(documents)
    if not documents:
        return ModelOverviewResult(outcome="rejected", diagnostics=tuple(diagnostics))
    checks: dict[str, list[OverviewCheck]] = {}
    relationships: list[OverviewRelationship] = []
    try:
        raw_acceptance = files.read_project_file(
            PurePosixPath("acceptance/build.json"), max_bytes=MAX_AUTHORING_XML_LENGTH
        )
        if identify:
            digests.append(("acceptance/build.json", sha256(raw_acceptance).hexdigest()))
        acceptance = BuildRequestV5.model_validate_json(raw_acceptance)
        if acceptance_out is not None:
            acceptance_out.append(acceptance)
        declared_checks = (*acceptance.expectations, *(item.expectation for item in acceptance.acceptance_requirements))
        for expectation in declared_checks:
            subject_products = dict.fromkeys(
                subject.child_product if isinstance(subject, PerParentRowsSubject) else subject.product
                for subject in expectation_subjects(expectation)
                if not isinstance(subject, DeclaredSinkRowsSubject)
            )
            for subject_product in subject_products:
                if _name(subject_product):
                    checks.setdefault(subject_product, []).append(OverviewCheck(kind=str(expectation.kind)))
                else:
                    diagnostics.append(OverviewDiagnostic(code="unknown_acceptance_subject"))
        for role in acceptance.product_roles:
            if not all(_name(value) for value in (role.product, role.field)):
                diagnostics.append(
                    OverviewDiagnostic(code="invalid_role", location=OverviewLocation(file="acceptance/build.json"))
                )
                continue
            if isinstance(role.role, ForeignKeyRole):
                if not all(_name(value) for value in (role.role.parent_product, role.role.parent_field)):
                    diagnostics.append(
                        OverviewDiagnostic(code="invalid_role", location=OverviewLocation(file="acceptance/build.json"))
                    )
                    continue
                relationships.append(
                    OverviewRelationship(
                        product=role.product,
                        field=role.field,
                        parent_product=role.role.parent_product,
                        parent_field=role.role.parent_field,
                    )
                )
    except (OSError, ValueError, UnicodeError, ValidationError):
        diagnostics.append(
            OverviewDiagnostic(code="acceptance_unavailable", location=OverviewLocation(file="acceptance/build.json"))
        )
    revision = sha256(json.dumps(digests).encode()).hexdigest() if identify else ""

    def identity(uri: str, node: etree._Element, column: str | None = None) -> str | None:
        if not identify:
            return None
        address = (revision, uri, node.getroottree().getpath(node), column)
        return sha256(json.dumps(address).encode()).hexdigest()

    # Site IDs depend on the complete descriptor and acceptance revision.
    include_sites: dict[str, list[OverviewIncludeSite]] = {}
    for included_uri, nodes in include_nodes.items():
        include_sites[included_uri] = []
        for uri, node in nodes:
            parent = next((a for a in node.iterancestors() if a.tag in _PRODUCT_TAGS), None)
            site_id = identity(uri, node)
            assert site_id is not None
            include_sites[included_uri].append(
                OverviewIncludeSite(
                    location=OverviewLocation(file=uri, line=node.sourceline),
                    include_site_id=site_id,
                    enclosing_product_id=identity(uri, parent) if parent is not None else None,
                )
            )

    products: list[OverviewProduct] = []
    clients = {
        identifier
        for _, root in documents
        for node in root.iter()
        if node.tag in {"memstore", "database", "mongodb"}
        if (identifier := _name(node.get("id"))) is not None
    }
    all_names: list[str] = []
    matched_count = 0
    declaration_count = 0
    source_categories: dict[str, int] = {}
    target_categories: dict[str, int] = {}
    nesting: dict[tuple[str, str], tuple[int, OverviewLocation]] = {}
    for uri, root in documents:
        for node in root.iter(*_PRODUCT_TAGS):
            declaration_count += 1
            name = _name(node.get("name"))
            location = OverviewLocation(file=uri, line=node.sourceline)
            source = _endpoint(node.get("source"), clients, exporters, target=False)
            targets = tuple(
                _endpoint(part, clients, exporters, target=True) for part in split_targets(node.get("target"))
            )
            if topology:
                source_categories[source.kind] = source_categories.get(source.kind, 0) + 1
                for target in targets:
                    target_categories[target.kind] = target_categories.get(target.kind, 0) + 1
            if name is None:
                diagnostics.append(OverviewDiagnostic(code="unknown_product_name", location=location))
                continue
            if topology:
                ancestor = next((a for a in node.iterancestors() if a.tag in _PRODUCT_TAGS), None)
                parent_name = _name(ancestor.get("name")) if ancestor is not None else None
                if parent_name is not None:
                    key = (parent_name, name)
                    pair_count, first_location = nesting.get(key, (0, location))
                    nesting[key] = (pair_count + 1, first_location)
            all_names.append(name)
            if product is not None and name != product:
                continue
            unresolved = any(endpoint.kind in {"dynamic", "unknown"} for endpoint in (source, *targets))
            if client is not None and not any(
                endpoint.kind == "client" and endpoint.value == client for endpoint in (source, *targets)
            ):
                if unresolved:
                    diagnostics.append(OverviewDiagnostic(code="dynamic_declaration", location=location))
                continue
            index = matched_count
            matched_count += 1
            node_id = identity(uri, node) if product == name or client is not None else None
            if declaration_id is not None and node_id != declaration_id:
                continue
            if limit is not None and not offset <= index < offset + limit:
                continue
            if unresolved:
                diagnostics.append(OverviewDiagnostic(code="dynamic_declaration", location=location))
            count = node.get("count")
            if count is not None and not count.isdecimal():
                diagnostics.append(OverviewDiagnostic(code="dynamic_count", location=location))
            fields: list[OverviewField] = []
            if product == name:

                def walk(
                    parent: etree._Element,
                    prefix: tuple[str, ...],
                    fields: list[OverviewField] = fields,
                    uri: str = uri,
                ) -> None:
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
                                            field_id=identity(uri, mapping),
                                        )
                                    )
                            continue
                        field_name = _name(child.get("name")) if child.tag in _FIELD_TAGS else None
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
                                    field_id=identity(uri, child),
                                )
                            )
                        walk(child, field_path)

                walk(node, (name,))
                if source.kind == "file" and node.get("columns"):
                    existing = {field.path for field in fields}
                    for raw_column in node.get("columns", "").split(","):
                        column = _name(raw_column.strip())
                        if column is None:
                            diagnostics.append(OverviewDiagnostic(code="unknown_field_name", location=location))
                        elif (name, column) not in existing:
                            fields.append(
                                OverviewField(
                                    name=column,
                                    kind="column",
                                    path=(name, column),
                                    location=location,
                                    field_id=identity(uri, node, column),
                                )
                            )
                            existing.add((name, column))
            if topology:
                continue
            lexical_parent = (
                next((a for a in node.iterancestors() if a.tag in _PRODUCT_TAGS), None) if identify else None
            )
            products.append(
                OverviewProduct(
                    name=name,
                    source=source,
                    targets=targets,
                    location=location,
                    checks=tuple(checks.get(name, [])),
                    fields=tuple(fields) if product == name else None,
                    declaration_id=node_id,
                    lexical_parent=OverviewLocation(file=uri, line=lexical_parent.sourceline)
                    if lexical_parent is not None
                    else None,
                    include_sites=tuple(include_sites[uri]) if identify and uri in include_sites else None,
                    include_sites_omitted=max(0, include_site_counts[uri] - _MAX_TOPOLOGY_LINKS)
                    if identify and uri in include_sites
                    else None,
                )
            )
    name_counts = Counter(all_names)
    if len(name_counts) != len(all_names):
        diagnostics.append(OverviewDiagnostic(code="duplicate_product"))
    if declaration_id is not None and not products:
        return ModelOverviewResult.from_input_error(
            "Declaration not found in this revision. Repeat the product lookup with identify=true."
        )
    if product is not None and not products:
        diagnostics.append(OverviewDiagnostic(code="product_not_found"))
    if identify and product is not None and name_counts[product] > 1:
        diagnostics.append(
            OverviewDiagnostic(
                code="ambiguous_acceptance_product",
                message="Acceptance uses product names and cannot identify one of these declarations.",
            )
        )
        products = [item.model_copy(update={"checks": ()}) for item in products]
        relationships = [edge for edge in relationships if product not in (edge.product, edge.parent_product)]
    if product is not None:
        opposite_counts = {
            name_counts[edge.parent_product if edge.product == product else edge.product]
            for edge in relationships
            if product in (edge.product, edge.parent_product)
        }
        if 0 in opposite_counts:
            diagnostics.append(
                OverviewDiagnostic(
                    code="missing_acceptance_endpoint",
                    message="An incident acceptance role names a product missing from the inspected declarations.",
                )
            )
        if any(count > 1 for count in opposite_counts):
            diagnostics.append(
                OverviewDiagnostic(
                    code="ambiguous_acceptance_endpoint",
                    message="An incident acceptance role names more than one declaration at its other endpoint.",
                )
            )
    if client is not None:
        # This is an authored view. A name-only contract cannot be joined to
        # several different declarations just because they mention the same client.
        products = [item.model_copy(update={"checks": ()}) if name_counts[item.name] > 1 else item for item in products]
        relationships = []
        if client not in clients:
            diagnostics.append(OverviewDiagnostic(code="client_not_found"))
    topology_result = None
    if topology:

        def bounded_labels(*values: str) -> bool:
            return all(len(value.encode("utf-8")) <= _MAX_TOPOLOGY_LABEL_BYTES for value in values)

        if topology_product is not None:
            relationships = [edge for edge in relationships if topology_product in (edge.product, edge.parent_product)]
            nesting = {pair: value for pair, value in nesting.items() if topology_product in pair}
        eligible_links = [
            edge
            for edge in relationships
            if bounded_labels(edge.product, edge.field, edge.parent_product, edge.parent_field)
        ][:_MAX_TOPOLOGY_LINKS]
        eligible_nesting = [
            (parent, child, count, location)
            for (parent, child), (count, location) in nesting.items()
            if bounded_labels(parent, child)
        ][:_MAX_TOPOLOGY_LINKS]
        topology_result = OverviewTopology(
            declaration_count=declaration_count,
            named_declaration_count=len(all_names),
            distinct_product_count=len(set(all_names)),
            source_categories=source_categories,
            target_categories=target_categories,
            declared_links=tuple(eligible_links),
            declared_links_omitted=len(relationships) - len(eligible_links),
            lexical_nesting=tuple(
                OverviewLexicalNesting(parent_product=parent, child_product=child, occurrences=count, location=location)
                for parent, child, count, location in eligible_nesting
            ),
            lexical_nesting_omitted=len(nesting) - len(eligible_nesting),
        )
        relationships = []
    if product is not None:
        relationships = [edge for edge in relationships if product in (edge.product, edge.parent_product)]
    elif limit is not None:
        # Pages are bounded summaries; inspect a product for its incident edges.
        relationships = []
    diagnostics_omitted = 0
    if (product is not None or client is not None or limit is not None or topology) and documents_out is None:
        diagnostics_omitted = max(0, len(diagnostics) - _MAX_SCOPED_DIAGNOSTICS)
        diagnostics = diagnostics[:_MAX_SCOPED_DIAGNOSTICS]
    return ModelOverviewResult(
        outcome="partial" if diagnostics or diagnostics_omitted else "ready",
        files=tuple(uri for uri, _ in documents),
        products=tuple(products),
        relationships=tuple(relationships),
        diagnostics=tuple(diagnostics),
        diagnostics_omitted=diagnostics_omitted,
        next_offset=offset + limit if limit is not None and offset + limit < matched_count else None,
        topology=topology_result,
    )
