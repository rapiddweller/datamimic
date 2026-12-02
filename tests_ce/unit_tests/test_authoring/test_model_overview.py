# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Model overview reads declarations and reports only static facts."""

from pathlib import Path, PurePosixPath

from datamimic_ce.authoring.projection.model_overview import model_overview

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
    summary = model_overview(FixtureFiles(), EXPORTERS)
    detail = model_overview(FixtureFiles(), EXPORTERS, "customers")
    assert summary.schema_version == "1"
    assert summary.outcome == detail.outcome == "ready"
    assert [product.name for product in summary.products] == ["customers", "orders"]
    assert all(product.fields is None for product in summary.products)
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
    assert model_overview(FixtureFiles(), EXPORTERS, "customers") == detail


def test_reads_only_descriptors_and_acceptance_and_redacts_values() -> None:
    files = FixtureFiles()
    overview = model_overview(files, EXPORTERS, "orders")
    assert set(files.reads) == {"datamimic.xml", "model/1_customers.xml", "model/orders.xml", "acceptance/build.json"}
    serialized = overview.model_dump_json()
    for private in (
        "MODEL_OVERVIEW_SQL_MARKER",
        "MODEL_OVERVIEW_SCRIPT_MARKER",
        "MODEL_OVERVIEW_VALUE_MARKER",
        "WONT_BE_READ",
    ):
        assert private not in serialized
    assert overview.products[0].source.value == "data/2026_customers.ent.csv"
    assert overview.products[1].source.value == "warehouse"
    assert [(target.kind, target.value) for target in overview.products[0].targets] == [
        ("client", "mem"),
        ("exporter", "JSON"),
    ]


def test_partial_results_keep_good_includes_when_others_cannot_be_read() -> None:
    overview = model_overview(FixtureFiles(entry="partial.xml", acceptance=False), EXPORTERS)
    assert overview.outcome == "partial"
    assert [product.name for product in overview.products] == ["orders"]
    assert {item.code for item in overview.diagnostics} == {
        "unknown_include",
        "unreadable_descriptor",
        "acceptance_unavailable",
    }


def test_optional_acceptance_and_unknown_product_are_visible() -> None:
    overview = model_overview(FixtureFiles(acceptance=False), EXPORTERS, "missing_product")
    assert overview.outcome == "partial"
    assert {item.code for item in overview.diagnostics} == {"acceptance_unavailable", "product_not_found"}
    assert all(product.fields is None for product in overview.products)


def test_unreadable_entry_rejects_without_reading_anything_else() -> None:
    files = FixtureFiles(entry="no-entry.xml")
    response = model_overview(files, EXPORTERS)
    assert response.outcome == "rejected"
    assert response.products == ()
    assert files.reads == ["datamimic.xml"]


def test_malformed_acceptance_is_partial_and_does_not_repeat_input() -> None:
    class MalformedAcceptance(FixtureFiles):
        def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
            if path.as_posix() == "acceptance/build.json":
                return b'{"version":"5.0","expectations":["BAD_ACCEPTANCE_MARKER"]}'
            return super().read_project_file(path, max_bytes=max_bytes)

    overview = model_overview(MalformedAcceptance(), EXPORTERS)
    assert overview.outcome == "partial"
    assert [product.name for product in overview.products] == ["customers", "orders"]
    assert [item.code for item in overview.diagnostics] == ["acceptance_unavailable"]
    assert "BAD_ACCEPTANCE_MARKER" not in overview.model_dump_json()
