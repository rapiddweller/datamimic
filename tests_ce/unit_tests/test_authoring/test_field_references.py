# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Acceptance cases for direct reference lookup through the Authoring application."""

from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application

FIXTURE = Path(__file__).parent / "fixtures" / "model_overview"
S75 = Path(__file__).resolve().parents[2] / "scenarios" / "s75_pseudonymize_exports"


def test_s75_links_the_order_field_to_its_role_and_grouping_check() -> None:
    application = create_authoring_application(workspace_root=S75)
    result = application.field_references("safe_orders", ("customer_pseudonym",))
    assert result.declaration is not None
    assert result.declaration.location.file == "model/30_orders.xml"
    assert result.declaration.location.line == 7
    payload = result.model_dump_json()
    assert "/product_roles/5/field" in payload
    assert "/expectations/8/group_by" in payload
    assert "/expectations/8/reference_key" not in payload


@pytest.mark.parametrize(
    ("product", "pointer", "other_pointer"),
    [
        ("orders", "/product_roles/1/field", "/product_roles/1/role/parent_field"),
        ("customers", "/product_roles/1/role/parent_field", "/product_roles/1/field"),
    ],
)
def test_same_named_fields_match_their_own_foreign_key_endpoint(product: str, pointer: str, other_pointer: str) -> None:
    application = create_authoring_application(workspace_root=FIXTURE)
    result = application.field_references(product, ("customer_id",))
    assert result.declaration is not None
    assert result.declaration.path == (product, "customer_id")
    payload = result.model_dump_json()
    assert f'"{pointer}"' in payload
    assert f'"{other_pointer}"' not in payload


def test_nested_field_path_preserves_its_segments() -> None:
    application = create_authoring_application(workspace_root=FIXTURE)
    result = application.field_references("customers", ("address", "country"))
    assert result.declaration is not None
    assert result.declaration.path == ("customers", "address", "country")
    assert result.references == ()


def test_composite_identifier_reference_respects_list_scope(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup><generate name="rows" count="1"><key name="code" constant="outer"/>'
        '<nestedKey name="items" type="list" count="1"><key name="id" constant="one"/>'
        '<key name="code" constant="inner"/></nestedKey></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance" / "build.json").write_text(
        '{"version":"5.0","product_roles":[{"product":"rows","list_field":"items","field":"id",'
        '"role":{"kind":"identifier","additional_fields":["code"]}}]}',
        encoding="utf-8",
    )
    application = create_authoring_application(workspace_root=tmp_path)
    nested = application.field_references("rows", ("items", "code"))
    outer = application.field_references("rows", ("code",))
    assert [reference.pointer for reference in nested.references] == ["/product_roles/0/role/additional_fields/0"]
    assert not outer.references


@pytest.mark.parametrize(
    "fields",
    ["", '<key name="id" constant="one"/><key name="id" constant="two"/>'],
    ids=["missing", "ambiguous"],
)
def test_missing_or_ambiguous_definition_has_no_selected_location(tmp_path: Path, fields: str) -> None:
    (tmp_path / "datamimic.xml").write_text(
        f'<setup><generate name="rows" count="1">{fields}</generate></setup>', encoding="utf-8"
    )
    application = create_authoring_application(workspace_root=tmp_path)
    result = application.field_references("rows", ("id",))
    assert result.declaration is None
    assert result.outcome != "ready"


def test_dynamic_include_keeps_the_known_definition_and_exposes_the_gap(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<generate name="rows" count="1"><key name="id" constant="one"/></generate>\n'
        '<include uri="{step}"/>\n</setup>',
        encoding="utf-8",
    )
    application = create_authoring_application(workspace_root=tmp_path)
    result = application.field_references("rows", ("id",))
    assert result.outcome == "partial"
    assert result.declaration is not None
    assert any(item.location and item.location.line == 3 for item in result.diagnostics)


def test_ambiguous_products_point_to_both_declarations_without_choosing_one(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<generate name="room" count="1"><key name="id" constant="first"/></generate>'
        '\n<include uri="step.xml"/>\n</setup>',
        encoding="utf-8",
    )
    (tmp_path / "step.xml").write_text(
        '<setup>\n<generate name="room" count="1"><key name="id" constant="second"/></generate>\n</setup>',
        encoding="utf-8",
    )
    result = create_authoring_application(workspace_root=tmp_path).field_references("room", ("id",))
    assert result.outcome == "rejected"
    assert result.declaration is None and not result.references
    assert {
        (item.location.file, item.location.line)
        for item in result.diagnostics
        if item.code == "ambiguous_field" and item.location
    } == {("datamimic.xml", 2), ("step.xml", 2)}


@pytest.mark.parametrize(
    "expression",
    ['count="{1 + 1}"', 'count="1" where="id == 1"'],
    ids=["interpolated-count", "where-clause"],
)
def test_opaque_expression_never_claims_complete_references(tmp_path: Path, expression: str) -> None:
    (tmp_path / "datamimic.xml").write_text(
        f'<setup><generate name="rows" {expression}><key name="id" constant="one"/></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance" / "build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    result = create_authoring_application(workspace_root=tmp_path).field_references("rows", ("id",))
    assert result.outcome == "partial"
    assert result.declaration is not None
    assert [item.code for item in result.diagnostics].count("opaque_expression") == 1


def test_opaque_expressions_are_reported_once_per_descriptor(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<generate name="rows" count="1">\n<key name="id" script="1"/>\n'
        '<key name="other" script="id"/>\n</generate>\n</setup>',
        encoding="utf-8",
    )
    result = create_authoring_application(workspace_root=tmp_path).field_references("rows", ("id",))
    opaque = [item for item in result.diagnostics if item.code == "opaque_expression"]
    assert len(opaque) == 1
    assert opaque[0].location is not None
    assert opaque[0].location.line == 3


@pytest.mark.parametrize(
    ("generator", "expected_outcome"),
    [("IncrementGenerator", "ready"), ("CtxGen(context=context)", "partial")],
)
def test_contextual_generator_is_reported_without_evaluating_it(
    tmp_path: Path, generator: str, expected_outcome: str
) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<generate name="rows" count="1"><key name="id" constant="one"/>\n'
        f'<key name="other" generator="{generator}"/>\n</generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    result = create_authoring_application(workspace_root=tmp_path).field_references("rows", ("id",))
    assert result.outcome == expected_outcome
    assert result.declaration is not None
    if expected_outcome == "partial":
        (diagnostic,) = result.diagnostics
        assert diagnostic.code == "opaque_expression"
        assert diagnostic.location is not None
        assert diagnostic.location.line == 3


@pytest.mark.parametrize(
    ("declaration", "marker"),
    [
        ('source="db" iterationSelector="SELECT id FROM t WHERE id = __my_id__"', "__my_id__"),
        ('string="item __my_id__"', "__my_id__"),
        ('source="values_in_current_row"', "values_in_current_row"),
    ],
)
def test_variable_dependency_is_reported_without_disclosing_its_expression(
    tmp_path: Path, declaration: str, marker: str
) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup>\n<database id="db"/>\n<generate name="rows" count="1">\n'
        '<key name="id" constant="one"/>\n'
        f'<variable name="v" {declaration}/>\n'
        "</generate></setup>",
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    result = create_authoring_application(workspace_root=tmp_path).field_references("rows", ("id",))
    assert result.outcome == "partial"
    (diagnostic,) = result.diagnostics
    assert diagnostic.code == "opaque_expression"
    assert diagnostic.location is not None
    assert diagnostic.location.line == 5
    assert marker not in result.model_dump_json()


@pytest.mark.parametrize(
    ("parents", "diagnostic"),
    [(0, "missing_acceptance_endpoint"), (1, None), (2, "ambiguous_acceptance_endpoint")],
)
@pytest.mark.parametrize("product", ["customers", "orders"])
def test_endpoint_resolution_is_independent_of_identity_output(
    tmp_path: Path, parents: int, diagnostic: str | None, product: str
) -> None:
    other = "customers" if product == "orders" else "orders"
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_bytes((FIXTURE / "acceptance/build.json").read_bytes())
    rows = "".join(
        f'<generate name="{name}" count="1"><key name="customer_id" constant="one"/></generate>'
        for name in [product] + [other] * parents
    )
    (tmp_path / "datamimic.xml").write_text(f"<setup>{rows}</setup>", encoding="utf-8")
    app = create_authoring_application(workspace_root=tmp_path)
    selected = app.model_overview(product=product, identify=True).products[0].declaration_id
    assert selected
    for declaration_id in (None, selected):
        result = app.field_references(product, ("customer_id",), declaration_id=declaration_id)
        assert result.outcome == ("partial" if diagnostic else "ready")
        assert [item.code for item in result.diagnostics] == ([diagnostic] if diagnostic else [])
        pointer = "/product_roles/1/field" if product == "orders" else "/product_roles/1/role/parent_field"
        assert pointer in {ref.pointer for ref in result.references}


def test_repeated_include_preserves_one_definition_and_reports_both_modes(tmp_path: Path) -> None:
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    (tmp_path / "datamimic.xml").write_text(
        '<setup><include uri="a.xml"/><include uri="a.xml"/></setup>', encoding="utf-8"
    )
    (tmp_path / "a.xml").write_text(
        '<setup><generate name="rows" count="1"><key name="id" constant="one"/></generate></setup>', encoding="utf-8"
    )
    app = create_authoring_application(workspace_root=tmp_path)
    (row,) = app.model_overview(product="rows", identify=True).products
    assert row.declaration_id and len(row.include_sites or ()) == 2
    for selected in (None, row.declaration_id):
        result = app.field_references("rows", ("id",), declaration_id=selected)
        assert result.declaration and result.declaration.location.file == "a.xml"
        assert result.outcome == "partial"
        assert [item.code for item in result.diagnostics] == ["repeated_include"]


def test_pointers_address_the_authored_contract_including_caller_checks_and_aliases(tmp_path: Path) -> None:
    import json

    (tmp_path / "datamimic.xml").write_text(
        '<setup><generate name="orders"><key name="code"/><nestedKey name="lines" type="list">'
        '<key name="code"/><key name="amount"/></nestedKey></generate></setup>',
        encoding="utf-8",
    )
    lines = {"kind": "product", "product": "orders", "list_field": "lines"}
    contract = {
        "version": "5.0",
        "expectations": [
            {"kind": "range", "subject": lines, "field": "amount", "min": 1, "max": 8},
            {"kind": "running_balance", "subject": lines, "field": "amount", "order_by": ["code"], "minimum": 0},
        ],
        "acceptance_requirements": [
            {
                "origin": "caller",
                "expectation": {
                    "kind": "group_count",
                    "subject": lines,
                    "group_by": "code",
                    "reference": {"kind": "product", "product": "orders"},
                    "reference_key": "code",
                    "count_field": "size",
                },
            }
        ],
    }
    (tmp_path / "acceptance").mkdir()
    build = tmp_path / "acceptance/build.json"
    build.write_text(json.dumps(contract), encoding="utf-8")
    app = create_authoring_application(workspace_root=tmp_path)
    for path, pointers in [
        (("code",), ["/acceptance_requirements/0/expectation/reference_key"]),
        (("lines", "code"), ["/expectations/1/order_by/0", "/acceptance_requirements/0/expectation/group_by"]),
        (("lines", "amount"), ["/expectations/0/field", "/expectations/1/field"]),
        (
            ("lines",),
            [
                "/expectations/0/subject/list_field",
                "/expectations/1/subject/list_field",
                "/acceptance_requirements/0/expectation/subject/list_field",
            ],
        ),
    ]:
        answer = app.field_references("orders", path)
        assert answer.outcome == "ready"
        assert [ref.pointer for ref in answer.references] == pointers
        for ref in answer.references:
            assert ref.location.file == "acceptance/build.json"
            value = contract
            for part in ref.pointer.split("/")[1:]:
                value = value[int(part)] if isinstance(value, list) else value[part]
            assert value == path[-1]


@pytest.mark.parametrize("changed", ["child.xml", "acceptance/build.json"])
def test_changed_dependency_invalidates_nested_selection_in_both_queries(tmp_path: Path, changed: str) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup><include uri="child.xml"/><generate name="rooms"><key name="id"/></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "child.xml").write_text(
        '<setup><generate name="rooms"><nestedKey name="address" type="dict"><key name="id"/></nestedKey>'
        "</generate></setup>",
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    app = create_authoring_application(workspace_root=tmp_path)
    detail = app.model_overview("rooms", identify=True)
    assert len(detail.products) == 2
    child = next(item for item in detail.products if item.location.file == "child.xml")
    assert child.fields and child.declaration_id
    nested = next(field for field in child.fields if field.path == ("rooms", "address", "id"))
    assert nested.field_id

    def lookup():
        return app.field_references(
            "rooms", ("address", "id"), declaration_id=child.declaration_id, field_id=nested.field_id
        )

    selected = lookup()
    assert selected.outcome == "partial"
    assert selected.declaration == nested
    assert {d.code for d in selected.diagnostics} == {"ambiguous_acceptance_product"}
    source = tmp_path / changed
    source.write_bytes(source.read_bytes() + b"\n")
    stale = lookup()
    overview = app.model_overview("rooms", declaration_id=child.declaration_id)
    assert stale.outcome == overview.outcome == "rejected"
    assert stale.diagnostics == overview.diagnostics
    assert stale.diagnostics[0].code == "input"
    assert stale.declaration is None and not stale.references and not overview.products
