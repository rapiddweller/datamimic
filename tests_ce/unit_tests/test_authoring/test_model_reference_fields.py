# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.engine.dsl.model.values.references.reference_field_model import ReferenceFieldModel


def test_reference_targets_are_fields_and_reference_label_is_not(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup><iterate name="rows" source="input.csv">'
        '<id name="identität" constant="1"/>'
        '<reference name="legacy" source="db" sourceType="parent" sourceKey="id"/>'
        '<nestedKey name="details"><reference name="selection" source="db" sourceType="parent">'
        '<field target="customer_id" sourceKey="id"/><field target="größe" sourceKey="size"/>'
        '<field target="SKU code" sourceKey="sku"/><field target="2026-id" sourceKey="year"/>'
        "</reference></nestedKey></iterate></setup>",
        encoding="utf-8",
    )
    app = create_authoring_application(workspace_root=tmp_path)
    overview = app.model_overview("rows")
    fields = overview.products[0].fields
    assert fields is not None
    assert {field.path for field in fields} == {
        ("rows", "identität"),
        ("rows", "legacy"),
        ("rows", "details"),
        ("rows", "details", "customer_id"),
        ("rows", "details", "größe"),
        ("rows", "details", "SKU code"),
        ("rows", "details", "2026-id"),
    }
    for path in (("identität",), ("legacy",), ("details", "customer_id"), ("details", "größe")):
        assert app.field_references("rows", path).declaration is not None
    assert app.field_references("rows", ("details", "selection")).declaration is None
    # These are accepted by the same DSL model used by ReferenceParser.
    for label in ("SKU code", "2026-id"):
        assert ReferenceFieldModel(target=label, sourceKey="key").target == label
        assert app.field_references("rows", ("details", label)).declaration is not None


def test_xml_attribute_output_is_identified_as_an_unresolved_shape(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<generate name="rooms" count="1"><key name="room" constant="R">\n'
        '<element name="floor" constant="1"/>\n</key></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    app = create_authoring_application(workspace_root=tmp_path)
    declared = app.field_references("rooms", ("room",))
    assert declared.outcome == "partial"
    assert declared.declaration is not None
    synthesized = app.field_references("rooms", ("room", "@floor"))
    assert synthesized.declaration is None
    location = next(item.location for item in synthesized.diagnostics if item.code == "unresolved_field_shape")
    assert location is not None
    assert (location.file, location.line) == ("datamimic.xml", 3)
