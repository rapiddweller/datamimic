# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Ordered inspection outputs from 2f4e7b83. Hash the JSON without sorting keys or removing IDs."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.application.inspection import inspect_model
from datamimic_ce.authoring.domain.model_facts import InspectionScope
from datamimic_ce.authoring.projection.field_references import field_references
from datamimic_ce.authoring.projection.model_overview import OverviewQuery, model_overview
from datamimic_ce.authoring.projection.relationships import model_relationships

ROOT = Path(__file__).parents[2]
FIXTURE = Path(__file__).parent / "fixtures" / "projection_2f4e7b83.json"
EXPORTERS = frozenset({"CSVExporter", "JSONExporter", "ConsoleExporter"})


def _digest(rows: list[str]) -> str:
    return sha256(json.dumps(rows).encode()).hexdigest()


def outcomes(project: Path) -> dict[str, str]:
    files = AuthoringWorkspaceContext(project)
    facts = inspect_model(files, EXPORTERS, InspectionScope(identify=True, relationships=True))
    relationships = [
        model_relationships(facts, product=name, identify=identify).model_dump_json()
        for name, identify in ((None, False), (None, True), ("absent", True))
    ]
    overview = [
        model_overview(facts, query).model_dump_json()
        for query in (
            OverviewQuery(),
            OverviewQuery(topology=True),
            OverviewQuery(limit=1),
            OverviewQuery(client="mem"),
        )
    ]
    fields = []
    references = []
    acceptance = []
    for product in facts.name_counts:
        detail = inspect_model(files, EXPORTERS, InspectionScope(product=product, identify=True, references=True))
        overview.append(model_overview(detail, OverviewQuery(product=product, identify=True)).model_dump_json())
        for path, refs in detail.acceptance.references.items():
            acceptance.append(json.dumps([path, [ref.model_dump_json() for ref in refs]]))
        for item in detail.select(product, None, identify=True):
            for field in item.fields or ():
                fields.append(field.model_dump_json())
                result = field_references(detail, product, field.path[1:], declaration_id=item.declaration_id)
                references.append(result.model_dump_json())
    return {
        "resolve": _digest([repr(facts.declarations), repr(facts.parent_usages), repr(facts.opaque_locations)]),
        "fields": _digest(fields),
        "acceptance": _digest(acceptance),
        "relationships": _digest(relationships),
        "overview": _digest(overview),
        "references": _digest(references),
    }


QUERIES = (
    OverviewQuery(),
    *(OverviewQuery(limit=n) for n in (False, 0, 1, 100, 101)),
    OverviewQuery(offset=-1),
    OverviewQuery(offset=1),
    OverviewQuery(product="p", limit=1),
    OverviewQuery(topology=True, product="p"),
    OverviewQuery(topology_product="p"),
    OverviewQuery(topology=True, topology_product=""),
    OverviewQuery(client=""),
    OverviewQuery(client="c", topology=True),
    OverviewQuery(product="p", client="c"),
    OverviewQuery(identify=True),
    OverviewQuery(identify=True, client="c"),
    OverviewQuery(declaration_id="id", client="c"),
    OverviewQuery(declaration_id="id", product="p"),
)

EXPECTED = json.loads(FIXTURE.read_text())


@pytest.mark.parametrize("project", EXPECTED["projects"])
def test_projection_equivalence(project: str) -> None:
    assert outcomes(ROOT / project) == EXPECTED["projects"][project]


def test_query_errors() -> None:
    assert [query.input_error() for query in QUERIES] == EXPECTED["errors"]
