# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Model overview reads declarations and reports only static facts."""

from pathlib import Path, PurePosixPath

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.application.inspection import inspect_model
from datamimic_ce.authoring.domain.model_facts import InspectionScope
from datamimic_ce.authoring.projection.field_references import field_references
from datamimic_ce.authoring.projection.model_overview import OverviewQuery, model_overview

FIXTURE = Path(__file__).parent / "fixtures" / "model_overview"
EXPORTERS = frozenset({"JSON"})


class FixtureFiles:
    def __init__(self, *, entry: str = "datamimic.xml", acceptance: bool = True) -> None:
        self.entry = entry
        self.acceptance = acceptance
        self.reads: list[str] = []

    def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
        assert max_bytes == 1_000_000
        name = path.as_posix()
        self.reads.append(name)
        if name == "datamimic.xml":
            name = self.entry
        if name == "acceptance/build.json" and not self.acceptance:
            raise FileNotFoundError(name)
        assert name in {
            "acceptance/build.json",
            "datamimic.xml",
            "partial.xml",
            "model/1_customers.xml",
            "model/orders.xml",
            "model/missing.xml",
            "no-entry.xml",
        }, name
        return (FIXTURE / name).read_bytes()

    def list_project_files(self) -> tuple[PurePosixPath, ...]:
        raise AssertionError("Overview must not inventory the workspace.")


def test_summary_and_product_filter_use_the_same_static_facts() -> None:
    files = FixtureFiles()
    facts = inspect_model(files, EXPORTERS, InspectionScope("customers", references=True))
    summary = model_overview(facts, OverviewQuery())
    detail = model_overview(facts, OverviewQuery(product="customers"))
    assert summary.schema_version == "1"
    assert summary.outcome == detail.outcome == "ready"
    assert [product.name for product in summary.products] == ["customers", "orders"]
    assert all(product.fields is None for product in summary.products)
    assert [item.name for item in detail.products] == ["customers"]
    assert detail.products[0].fields is not None
    fields = {tuple(field.path): field.location for field in detail.products[0].fields}
    assert ("customers", "internal_variable") not in fields
    assert fields["customers", "status"].line == 3
    assert fields["customers", "address", "country"].file == "model/1_customers.xml"
    assert fields["customers", "address", "country"].line == 7
    assert {check.kind for check in summary.products[0].checks} == {"exact_count"}
    (relationship,) = summary.relationships
    assert relationship.status == "declared"
    assert (relationship.product, relationship.field, relationship.parent_product, relationship.parent_field) == (
        "orders",
        "customer_id",
        "customers",
        "customer_id",
    )
    page = model_overview(facts, OverviewQuery(limit=1, offset=1))
    topology = model_overview(facts, OverviewQuery(topology=True))
    references = field_references(facts, "customers", ("customer_id",))
    assert page.products == summary.products[1:]
    assert topology.topology is not None
    assert topology.topology.declared_links == summary.relationships
    assert references.declaration in detail.products[0].fields
    assert [item.pointer for item in references.references] == [
        "/product_roles/0/field",
        "/product_roles/1/role/parent_field",
    ]
    assert files.reads == ["datamimic.xml", "model/1_customers.xml", "model/orders.xml", "acceptance/build.json"]


def test_reads_only_descriptors_and_acceptance_and_redacts_values() -> None:
    files = FixtureFiles()
    overview = model_overview(
        inspect_model(files, EXPORTERS, InspectionScope("orders")), OverviewQuery(product="orders")
    )
    assert set(files.reads) == {"datamimic.xml", "model/1_customers.xml", "model/orders.xml", "acceptance/build.json"}
    serialized = overview.model_dump_json()
    for private in (
        "MODEL_OVERVIEW_SQL_MARKER",
        "MODEL_OVERVIEW_SCRIPT_MARKER",
        "MODEL_OVERVIEW_VALUE_MARKER",
        "WONT_BE_READ",
    ):
        assert private not in serialized
    assert [item.name for item in overview.products] == ["orders"]
    assert overview.products[0].source.value == "warehouse"


def test_partial_results_keep_good_includes_when_others_cannot_be_read() -> None:
    overview = model_overview(
        inspect_model(FixtureFiles(entry="partial.xml", acceptance=False), EXPORTERS, InspectionScope()),
        OverviewQuery(),
    )
    assert overview.outcome == "partial"
    assert [product.name for product in overview.products] == ["orders"]
    assert {item.code for item in overview.diagnostics} == {
        "unknown_include",
        "unreadable_descriptor",
        "acceptance_unavailable",
    }


def test_identified_product_reports_bounded_lexical_include_sites() -> None:
    class Files:
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            if str(path) == "datamimic.xml":
                return (
                    '<setup><generate name="outer" count="2">'
                    + '<include uri="child.xml"/>' * 21
                    + '</generate><include uri="{dynamic}"/></setup>'
                ).encode()
            if str(path) == "child.xml":
                return b'<setup><generate name="child" count="1"/></setup>'
            raise FileNotFoundError(str(path))

    files = Files()
    child = model_overview(
        inspect_model(files, EXPORTERS, InspectionScope("child", identify=True)),
        OverviewQuery(product="child", identify=True),
    ).products[0]
    outer = model_overview(
        inspect_model(files, EXPORTERS, InspectionScope("outer", identify=True)),
        OverviewQuery(product="outer", identify=True),
    ).products[0]
    assert child.include_sites is not None
    assert len(child.include_sites) == 20
    assert child.include_sites_omitted == 1
    assert len({site.include_site_id for site in child.include_sites}) == 20
    assert all(site.enclosing_product_id == outer.declaration_id for site in child.include_sites)
    assert all(site.location.file == "datamimic.xml" for site in child.include_sites)
    assert (
        model_overview(inspect_model(files, EXPORTERS, InspectionScope("child")), OverviewQuery(product="child"))
        .products[0]
        .include_sites
        is None
    )


def test_include_sites_are_immediate_lexical_edges_even_with_cycles_and_dynamic_paths() -> None:
    class Files:
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            contents = {
                "datamimic.xml": '<setup><include uri="middle.xml"/><include uri="{dynamic}"/></setup>',
                "middle.xml": '<setup><include uri="leaf.xml"/></setup>',
                "leaf.xml": '<setup><include uri="middle.xml"/><generate name="leaf" count="1"/></setup>',
            }
            try:
                return contents[str(path)].encode()
            except KeyError:
                raise FileNotFoundError(str(path)) from None

    result = model_overview(
        inspect_model(Files(), EXPORTERS, InspectionScope("leaf", identify=True)),
        OverviewQuery(product="leaf", identify=True),
    )
    (leaf,) = result.products
    assert leaf.include_sites is not None
    assert len(leaf.include_sites) == 1
    assert leaf.include_sites[0].location.file == "middle.xml"
    assert leaf.include_sites[0].enclosing_product_id is None
    assert {diagnostic.code for diagnostic in result.diagnostics} >= {"unknown_include", "include_cycle"}
    assert "declaration_id" not in leaf.include_sites[0].model_dump()


def test_optional_acceptance_and_unknown_product_are_visible() -> None:
    overview = model_overview(
        inspect_model(FixtureFiles(acceptance=False), EXPORTERS, InspectionScope("missing_product")),
        OverviewQuery(product="missing_product"),
    )
    assert overview.outcome == "partial"
    assert {item.code for item in overview.diagnostics} == {"acceptance_unavailable", "product_not_found"}
    assert overview.products == ()


def test_unreadable_entry_rejects_without_reading_anything_else() -> None:
    files = FixtureFiles(entry="no-entry.xml")
    response = model_overview(inspect_model(files, EXPORTERS, InspectionScope()), OverviewQuery())
    assert response.outcome == "rejected"
    assert response.products == ()
    assert files.reads == ["datamimic.xml"]


def test_malformed_acceptance_is_partial_and_does_not_repeat_input() -> None:
    class MalformedAcceptance(FixtureFiles):
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            if path.as_posix() == "acceptance/build.json":
                return b'{"version":"5.0","expectations":["BAD_ACCEPTANCE_MARKER"]}'
            return super().read_project_file(path, max_bytes=max_bytes)

    overview = model_overview(inspect_model(MalformedAcceptance(), EXPORTERS, InspectionScope()), OverviewQuery())
    assert overview.outcome == "partial"
    assert [product.name for product in overview.products] == ["customers", "orders"]
    assert [item.code for item in overview.diagnostics] == ["acceptance_unavailable"]
    assert "BAD_ACCEPTANCE_MARKER" not in overview.model_dump_json()


def test_pagination_is_bounded_and_stable_with_local_diagnostics() -> None:
    class LargeFiles:
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            if path.as_posix() != "datamimic.xml":
                raise FileNotFoundError(path)
            products = "".join(f'<generate name="p{i}" count="${{dynamic}}"/>' for i in range(600))
            return f"<setup>{products}</setup>".encode()

    files = LargeFiles()
    facts = inspect_model(files, EXPORTERS, InspectionScope())
    pages = [model_overview(facts, OverviewQuery(limit=100, offset=i)) for i in range(0, 600, 100)]
    assert [page.next_offset for page in pages] == [100, 200, 300, 400, 500, None]
    assert [p.name for page in pages for p in page.products] == [f"p{i}" for i in range(600)]
    assert all(len(page.model_dump_json()) < 50_000 for page in pages)
    assert all(sum(d.code == "dynamic_count" for d in page.diagnostics) == 99 for page in pages)
    assert all(any(d.code == "acceptance_unavailable" for d in page.diagnostics) for page in pages)
    assert all(page.diagnostics_omitted == 1 for page in pages)
    assert model_overview(facts, OverviewQuery(limit=100, offset=600)).products == ()
    focused = model_overview(inspect_model(files, EXPORTERS, InspectionScope("p599")), OverviewQuery(product="p599"))
    assert [p.name for p in focused.products] == ["p599"]
    assert sum(d.code == "dynamic_count" for d in focused.diagnostics) == 1


def test_pagination_rejects_invalid_arguments() -> None:
    app = create_authoring_application(workspace_root=FIXTURE)
    for kwargs in (
        {"limit": 0},
        {"limit": 101},
        {"limit": True},
        {"offset": -1},
        {"offset": 1},
        {"product": "customers", "limit": 1},
        {"product": "customers", "offset": 1},
    ):
        result = app.model_overview(**kwargs)
        assert result.outcome == "rejected"
        assert result.diagnostics[0].code == "input"
        assert result.diagnostics[0].message


def test_product_focus_keeps_incident_edges() -> None:
    focused = model_overview(
        inspect_model(FixtureFiles(), EXPORTERS, InspectionScope("orders")), OverviewQuery(product="orders")
    )
    assert [p.name for p in focused.products] == ["orders"]
    assert len(focused.relationships) == 1
    assert (
        model_overview(
            inspect_model(FixtureFiles(), EXPORTERS, InspectionScope("missing")), OverviewQuery(product="missing")
        ).relationships
        == ()
    )
    assert (
        model_overview(
            inspect_model(FixtureFiles(), EXPORTERS, InspectionScope()), OverviewQuery(limit=1)
        ).relationships
        == ()
    )


def test_scoped_results_bound_global_diagnostics_without_hiding_omissions() -> None:
    class MalformedFiles:
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            if path.as_posix() != "datamimic.xml":
                raise FileNotFoundError(path)
            return ("<setup>" + "<generate/>" * 1000 + '<generate name="healthy"/>' + "</setup>").encode()

    files = MalformedFiles()
    summary = model_overview(inspect_model(files, EXPORTERS, InspectionScope()), OverviewQuery())
    assert len(summary.diagnostics) == 1001
    assert summary.diagnostics_omitted == 0
    for result in (
        model_overview(inspect_model(files, EXPORTERS, InspectionScope()), OverviewQuery(limit=1)),
        model_overview(inspect_model(files, EXPORTERS, InspectionScope("healthy")), OverviewQuery(product="healthy")),
    ):
        assert result.outcome == "partial"
        assert [p.name for p in result.products] == ["healthy"]
        assert len(result.diagnostics) == 100
        assert result.diagnostics_omitted == 901
        assert len(result.model_dump_json()) < 50_000


def test_topology_reports_static_nearest_nesting_and_bounded_pairs() -> None:
    class NestedFiles(FixtureFiles):
        def read_project_file(self, path, *, max_bytes):
            if str(path) == "datamimic.xml":
                children = "".join(f'<generate name="child{i}"/>' for i in range(25))
                return f'<setup><generate name="parent">{children}<generate name="child0"/></generate></setup>'.encode()
            raise FileNotFoundError

    result = model_overview(inspect_model(NestedFiles(), EXPORTERS, InspectionScope()), OverviewQuery(topology=True))
    assert result.topology is not None
    assert result.topology.declaration_count == 27
    assert result.topology.distinct_product_count == 26
    assert len(result.topology.lexical_nesting) == 20
    assert result.topology.lexical_nesting_omitted == 5
    first = result.topology.lexical_nesting[0]
    assert (first.parent_product, first.child_product, first.occurrences) == ("parent", "child0", 2)
    assert first.location.file == "datamimic.xml" and first.location.line == 1


def test_topology_omits_overlong_labels_and_never_skips_an_unnamed_parent() -> None:
    import json

    short = "x" * 128
    long_name = "x" * 129

    class LargeLabels(FixtureFiles):
        def read_project_file(self, path, *, max_bytes):
            if str(path) == "datamimic.xml":
                return (
                    f'<setup><generate name="{long_name}">'
                    + "".join(f'<generate name="c{i}"/>' for i in range(25))
                    + f'</generate><generate name="{short}"><generate name="kept"/></generate>'
                    + '<generate name="outer"><generate><generate name="inner"/></generate></generate></setup>'
                ).encode()
            if str(path) == "acceptance/build.json":
                roles = [
                    {
                        "product": product,
                        "field": "fk",
                        "role": {"kind": "foreign_key", "parent_product": "p", "parent_field": "id"},
                    }
                    for product in (long_name, short)
                ]
                return json.dumps({"version": "5.0", "product_roles": roles}).encode()
            raise FileNotFoundError

    result = model_overview(inspect_model(LargeLabels(), EXPORTERS, InspectionScope()), OverviewQuery(topology=True))
    assert result.topology is not None
    assert len(result.topology.lexical_nesting) == 1
    assert result.topology.lexical_nesting[0].parent_product == short
    assert result.topology.lexical_nesting_omitted == 25
    assert len(result.topology.declared_links) == 1
    assert result.topology.declared_links[0].product == short
    assert result.topology.declared_links_omitted == 1
    assert len(result.model_dump_json().encode()) < 5000


def test_summary_cannot_silently_answer_a_detail_query() -> None:
    import pytest

    facts = inspect_model(FixtureFiles(), EXPORTERS, InspectionScope())
    assert all(item.fields is None for item in facts.declarations)
    with pytest.raises(ValueError, match="does not cover"):
        field_references(facts, "orders", ("customer_id",))
    with pytest.raises(ValueError, match="does not cover"):
        model_overview(facts, OverviewQuery(product="orders"))
    detail = inspect_model(FixtureFiles(), EXPORTERS, InspectionScope("orders"))
    assert not detail.opaque_locations
    with pytest.raises(ValueError, match="does not cover field references"):
        field_references(detail, "orders", ("customer_id",))
