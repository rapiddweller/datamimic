# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Select and bound static declaration evidence without reading the workspace."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from datamimic_ce.authoring.domain.model_facts import Declaration, ModelFacts
from datamimic_ce.authoring.domain.model_overview import (
    INVALID_ID_SCOPE,
    STALE_DECLARATION,
    EndpointKind,
    InspectionOutcome,
    ModelOverviewResult,
    OverviewDiagnostic,
    OverviewLexicalNesting,
    OverviewLocation,
    OverviewProduct,
    OverviewRelationship,
    OverviewTopology,
)

_MAX_SCOPED_DIAGNOSTICS = 100
_MAX_TOPOLOGY_LINKS = 20
_MAX_TOPOLOGY_LABEL_BYTES = 128


@dataclass(frozen=True, slots=True, kw_only=True)
class OverviewQuery:
    product: str | None = None
    limit: int | None = None
    offset: int = 0
    topology: bool = False
    topology_product: str | None = None
    identify: bool = False
    client: str | None = None
    declaration_id: str | None = None

    @property
    def with_ids(self) -> bool:
        return self.identify or self.declaration_id is not None

    def _pagination_error(self) -> str | None:
        if self.limit is not None and (type(self.limit) is not int or not 1 <= self.limit <= 100):
            return "limit must be an integer between 1 and 100"
        if type(self.offset) is not int or self.offset < 0:
            return "offset must be a non-negative integer"
        if self.product is not None and (self.limit is not None or self.offset != 0):
            return "product cannot be combined with limit or offset"
        if self.limit is None and self.offset != 0:
            return "offset requires limit"

        return None

    def input_error(self) -> str | None:
        pagination_error = self._pagination_error()
        if pagination_error:
            return pagination_error
        if self.topology and (self.product is not None or self.limit is not None or self.offset != 0):
            return "topology cannot be combined with product, limit or offset"

        if self.topology_product is not None and (not self.topology or not self.topology_product):
            return "topology_product requires topology and a nonempty product name"
        if self.client is not None and (not self.client or self.topology or self.product is not None):
            return "client requires a nonempty ID and cannot be combined with topology or product"
        if (self.with_ids and not (self.product or self.client)) or (
            self.declaration_id is not None and not self.product
        ):
            return INVALID_ID_SCOPE

        return None


def _topology(facts: ModelFacts, topology_product: str | None) -> OverviewTopology:
    source_categories: Counter[str] = Counter()
    target_categories: Counter[str] = Counter()
    nesting: dict[tuple[str, str], tuple[int, OverviewLocation]] = {}
    for item in facts.declarations:
        source_categories[item.source.kind] += 1
        target_categories.update(target.kind for target in item.targets)
        if item.name and item.parent_name:
            key = (item.parent_name, item.name)
            pair_count, first_location = nesting.get(key, (0, item.location))
            nesting[key] = (pair_count + 1, first_location)
    relationships = list(facts.acceptance.relationships)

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
    return OverviewTopology(
        declaration_count=len(facts.declarations),
        named_declaration_count=sum(facts.name_counts.values()),
        distinct_product_count=len(facts.name_counts),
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


def _overview_product(facts: ModelFacts, query: OverviewQuery, item: Declaration, name: str) -> OverviewProduct:
    location = item.location
    product = query.product
    sites = facts.include_sites.get(location.file) if query.with_ids else None
    ambiguous = (query.with_ids or query.client is not None) and facts.name_counts[name] > 1
    return OverviewProduct(
        name=name,
        source=item.source,
        targets=item.targets,
        location=location,
        checks=() if ambiguous else facts.acceptance.checks.get(name, ()),
        fields=item.fields if product is not None else None,
        declaration_id=item.declaration_id if query.with_ids else None,
        lexical_parent=item.parent_location if query.with_ids else None,
        include_sites=sites,
        include_sites_omitted=facts.include_site_counts[location.file] - len(sites) if sites is not None else None,
    )


def _matches_client(item: Declaration, client: str | None) -> bool:
    return client is None or any(
        endpoint.kind == EndpointKind.CLIENT and endpoint.value == client for endpoint in (item.source, *item.targets)
    )


def _matching_declarations(
    facts: ModelFacts, query: OverviewQuery, diagnostics: list[OverviewDiagnostic]
) -> Iterator[tuple[str, Declaration]]:
    for item in facts.select(query.product, query.declaration_id, identify=query.with_ids):
        name = item.name
        location = item.location
        if name is None:
            diagnostics.append(OverviewDiagnostic(code="unknown_product_name", location=location))
            continue
        if not _matches_client(item, query.client):
            if item.unresolved:
                diagnostics.append(OverviewDiagnostic(code="dynamic_declaration", location=location))
            continue
        yield name, item


def _select_products(
    facts: ModelFacts, query: OverviewQuery, diagnostics: list[OverviewDiagnostic]
) -> tuple[tuple[OverviewProduct, ...], int | None]:
    product = query.product
    products: list[OverviewProduct] = []
    matched_count = 0
    for name, item in _matching_declarations(facts, query, diagnostics):
        location = item.location
        index = matched_count
        matched_count += 1
        if query.limit is not None and not query.offset <= index < query.offset + query.limit:
            continue
        if item.unresolved:
            diagnostics.append(OverviewDiagnostic(code="dynamic_declaration", location=location))
        if item.dynamic_count:
            diagnostics.append(OverviewDiagnostic(code="dynamic_count", location=location))
        if query.topology:
            continue
        if product is not None:
            diagnostics.extend(item.field_diagnostics)
        products.append(_overview_product(facts, query, item, name))
    next_offset = None
    if query.limit is not None and query.offset + query.limit < matched_count:
        next_offset = query.offset + query.limit
    return tuple(products), next_offset


def _relationships(facts: ModelFacts, query: OverviewQuery) -> tuple[OverviewRelationship, ...]:
    product = query.product
    if product is not None:
        if query.with_ids and facts.name_counts.get(product, 0) > 1:
            return ()
        return tuple(edge for edge in facts.acceptance.relationships if product in (edge.product, edge.parent_product))
    if query.client is not None or query.limit is not None or query.topology:
        return ()
    return facts.acceptance.relationships


def model_overview(facts: ModelFacts, query: OverviewQuery) -> ModelOverviewResult:
    if not facts.files:
        return ModelOverviewResult(outcome=InspectionOutcome.REJECTED, diagnostics=facts.diagnostics)
    product = query.product
    diagnostics = [*facts.diagnostics, *facts.acceptance.diagnostics]
    products, next_offset = _select_products(facts, query, diagnostics)
    if any(n > 1 for n in facts.name_counts.values()):
        diagnostics.append(OverviewDiagnostic(code="duplicate_product"))
    if query.declaration_id is not None and not products:
        return ModelOverviewResult.from_input_error(STALE_DECLARATION)
    if product is not None:
        if not products:
            diagnostics.append(OverviewDiagnostic(code="product_not_found"))
        diagnostics.extend(facts.product_diagnostics(product))
    if query.client is not None and query.client not in facts.clients:
        diagnostics.append(OverviewDiagnostic(code="client_not_found"))
    diagnostics_omitted = 0
    if product is not None or query.client is not None or query.limit is not None or query.topology:
        diagnostics_omitted = max(0, len(diagnostics) - _MAX_SCOPED_DIAGNOSTICS)
        diagnostics = diagnostics[:_MAX_SCOPED_DIAGNOSTICS]
    return ModelOverviewResult(
        outcome=InspectionOutcome.PARTIAL if diagnostics or diagnostics_omitted else InspectionOutcome.READY,
        files=facts.files,
        products=products,
        relationships=_relationships(facts, query),
        diagnostics=tuple(diagnostics),
        diagnostics_omitted=diagnostics_omitted,
        next_offset=next_offset,
        topology=_topology(facts, query.topology_product) if query.topology else None,
    )
