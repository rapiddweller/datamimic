# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Semantic relationship ownership: exact parent copies, declared foreign keys and consumer-intent inspection."""

import json
from pathlib import Path

import pytest

import datamimic_ce.authoring as authoring
import datamimic_ce.authoring.contracts as contracts
from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.coverage import ExpectationResult, ListedExpectation
from datamimic_ce.authoring.domain.expectations import ProductRowsSubject
from datamimic_ce.authoring.domain.requests import ReadyBuild
from datamimic_ce.authoring.domain.script_semantics import (
    ScriptScope,
    exact_scope_field_reference,
    is_exact_scope_field_reference,
)

BUILDING_ROOMS = Path(__file__).parent / "fixtures" / "building_rooms"


def _project(root: Path, xml: str, acceptance: dict[str, object] | None = None) -> None:
    (root / "datamimic.xml").write_text(xml, encoding="utf-8")
    (root / "acceptance").mkdir(exist_ok=True)
    (root / "acceptance" / "build.json").write_text(json.dumps(acceptance or {"version": "5.0"}), encoding="utf-8")


def _fk(product: str, field: str, parent: str, parent_field: str) -> dict[str, object]:
    return {
        "product": product,
        "field": field,
        "role": {"kind": "foreign_key", "parent_product": parent, "parent_field": parent_field},
    }


def _identifier(product: str, field: str, *additional: str) -> dict[str, object]:
    role: dict[str, object] = {"kind": "identifier"}
    if additional:
        role["additional_fields"] = list(additional)
    return {"product": product, "field": field, "role": role}


# --- exact scoped reference recognition ---


@pytest.mark.parametrize(
    ("script", "scope", "expected"),
    [
        ("parent.code", ScriptScope.PARENT, "code"),
        ("this.id", ScriptScope.CURRENT, "id"),
        ("parent.code + 1", ScriptScope.PARENT, None),
        ("parent.a.b", ScriptScope.PARENT, None),
        ("parent.code(", ScriptScope.PARENT, None),
        ("this.id", ScriptScope.PARENT, None),
        ("code", ScriptScope.PARENT, None),
    ],
    ids=["parent", "this", "arithmetic", "nested-attribute", "syntax-error", "wrong-scope", "bare-name"],
)
def test_exact_scope_field_reference_equivalence_classes(script: str, scope: ScriptScope, expected: str | None) -> None:
    assert exact_scope_field_reference(script, scope) == expected
    if expected is not None:
        assert is_exact_scope_field_reference(script, scope, expected)
    assert not is_exact_scope_field_reference(script, scope, "other")


# --- field references ---


def test_field_references_report_the_exact_parent_copy_and_stay_ready() -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    result = app.field_references("buildings", ("code",))
    assert result.outcome == "ready"
    by_kind = {(item.kind, item.pointer) for item in result.references}
    assert ("product_role", "/product_roles/0/field") in by_kind
    assert ("foreign_key_parent", "/product_roles/1/role/parent_field") in by_kind
    (copy,) = [item for item in result.references if item.kind == "parent_field_reference"]
    assert copy.pointer == "rooms.building_code"
    assert (copy.location.file, copy.location.line) == ("model/rooms.xml", 5)


def test_a_transformed_parent_value_stays_opaque_and_is_not_a_reference(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="buildings" count="1"><key name="code" constant="1"/>'
        '<generate name="rooms" count="1"><key name="building_code" script="parent.code + 1"/></generate>'
        "</generate></setup>",
    )
    result = create_authoring_application(workspace_root=tmp_path).field_references("buildings", ("code",))
    assert result.outcome == "partial"
    assert [item.code for item in result.diagnostics] == ["opaque_expression"]
    assert not [item for item in result.references if item.kind == "parent_field_reference"]


@pytest.mark.parametrize(
    "key",
    [
        '<key name="a" script="this.x"/>',
        '<key name="a" script="1"/>',
        '<key name="a" script="parent.code" condition="True"/>',
        '<key name="a" script="parent.code" defaultValue="1"/>',
        '<key name="a" script="parent.code" generator="CtxGen(context=context)"/>',
        '<key name="a" script="{parent.code}"/>',
        '<key name="a" script="parent.code" selector="x"/>',
    ],
)
def test_only_an_exact_parent_copy_is_resolved(tmp_path: Path, key: str) -> None:
    _project(
        tmp_path,
        '<setup><generate name="buildings" count="1"><key name="code" constant="1"/>'
        f'<generate name="rooms" count="1">{key}</generate></generate></setup>',
    )
    result = create_authoring_application(workspace_root=tmp_path).field_references("buildings", ("code",))
    assert result.outcome == "partial"
    assert "opaque_expression" in {item.code for item in result.diagnostics}


def test_a_top_level_parent_script_is_not_a_resolved_reference(tmp_path: Path) -> None:
    _project(tmp_path, '<setup><generate name="rows" count="1"><key name="a" script="parent.code"/></generate></setup>')
    result = create_authoring_application(workspace_root=tmp_path).field_references("rows", ("a",))
    assert result.outcome == "partial"


# --- inspect_relationships on the migrated fixture ---


def test_inspect_relationships_on_the_migrated_fixture() -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    result = app.inspect_relationships(identify=True)
    assert result.outcome == "ready"
    (rel,) = result.relationships
    assert rel.mechanism == "exact_parent_copy"
    assert rel.evidence.model_dump() == {
        "declared": True,
        "resolved": True,
        "required": True,
        "observed": False,
        "unresolved": (),
    }
    assert (rel.child_product, rel.child_field, rel.parent_product, rel.parent_field) == (
        "rooms",
        "building_code",
        "buildings",
        "code",
    )
    assert rel.parent_key_scope == "global"
    assert rel.acceptance_pointer == "/product_roles/1"
    assert rel.child_declaration_id and rel.child_field_id and rel.parent_declaration_id and rel.parent_field_id
    assert (rel.child_location.file, rel.child_location.line) == ("model/rooms.xml", 5)  # type: ignore[union-attr]
    plain = app.inspect_relationships()
    assert plain.relationships[0].child_declaration_id is None and plain.relationships[0].parent_field_id is None


def test_the_product_filter_matches_either_end() -> None:
    app = create_authoring_application(workspace_root=BUILDING_ROOMS)
    assert len(app.inspect_relationships("buildings").relationships) == 1
    assert len(app.inspect_relationships("rooms").relationships) == 1


# --- Building-Room migration walkthrough ---

_WALKTHROUGH_XML = (
    '<setup rngSeed="3"><generate name="buildings" count="2">'
    '<key name="seq" generator="IncrementGenerator"/>'
    '<key name="id" script="seq + 99"/><key name="code" script="\'B\' + str(seq)"/>'
    '<generate name="rooms" count="2">'
    '<key name="building_id" script="parent.id"/><key name="room_no" generator="IncrementGenerator"/>'
    "</generate></generate></setup>"
)


def _walkthrough_acceptance(*, identifier: str, parent_field: str) -> dict[str, object]:
    return {
        "version": "5.0",
        "product_roles": [_identifier("buildings", identifier), _fk("rooms", "building_id", "buildings", parent_field)],
        "expectations": [
            {"kind": "exact_count", "subject": {"kind": "product", "product": "buildings"}, "count": 2},
            {"kind": "exact_count", "subject": {"kind": "product", "product": "rooms"}, "count": 4},
        ],
    }


def test_building_room_migration_from_id_to_code(tmp_path: Path) -> None:
    _project(tmp_path, _WALKTHROUGH_XML, _walkthrough_acceptance(identifier="id", parent_field="id"))
    app = create_authoring_application(workspace_root=tmp_path)

    # 1. Discover the existing link.
    (before,) = app.inspect_relationships("rooms").relationships
    assert (before.parent_field, before.mechanism, before.evidence.resolved) == ("id", "exact_parent_copy", True)
    assert before.parent_key_scope == "global"
    usage = app.field_references("buildings", ("id",))
    assert [item.pointer for item in usage.references if item.kind == "parent_field_reference"] == ["rooms.building_id"]
    assert isinstance(app.build(), ReadyBuild)

    # 2. Nothing yet declares or copies buildings.code.
    assert [item.parent_field for item in app.inspect_relationships("buildings").relationships] == ["id"]
    assert app.field_references("buildings", ("code",)).references == ()

    # 3. Negative control: point the role at code, keep copying id.
    _project(tmp_path, _WALKTHROUGH_XML, _walkthrough_acceptance(identifier="code", parent_field="code"))
    (broken, stray) = app.inspect_relationships("rooms").relationships
    # The scripted ids in this project are opaque, so the gap names that too.
    assert broken.evidence.unresolved == ("missing_exact_parent_copy", "opaque_expression")
    assert not broken.evidence.resolved and broken.mechanism == "declared_foreign_key"
    assert broken.parent_key_scope == "global"
    assert (stray.mechanism, stray.parent_field, stray.evidence.required, stray.parent_key_scope) == (
        "exact_parent_copy",
        "id",
        False,
        "undeclared",
    )
    assert not isinstance(app.build(), ReadyBuild)

    # 4. Migrate the script. Build proves it and names the target of the foreign key.
    _project(
        tmp_path,
        _WALKTHROUGH_XML.replace("parent.id", "parent.code"),
        _walkthrough_acceptance(identifier="code", parent_field="code"),
    )
    (after,) = app.inspect_relationships("rooms").relationships
    assert after.evidence.model_dump() == {
        "declared": True,
        "resolved": True,
        "required": True,
        "observed": False,
        "unresolved": (),
    }
    build = app.build()
    assert isinstance(build, ReadyBuild)
    (listed,) = [item for item in build.expectations.items if item.kind == "foreign_key"]  # type: ignore[union-attr]
    assert listed.target_subject == ProductRowsSubject(product="buildings")
    assert listed.target_field == "code"
    assert listed.field == "building_id"


# --- relationship equivalence classes ---


def test_lexical_nesting_alone_is_unresolved(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" constant="2"/></generate></generate></setup>',
    )
    result = create_authoring_application(workspace_root=tmp_path).inspect_relationships()
    (rel,) = result.relationships
    assert rel.mechanism == "lexical_nesting"
    assert rel.evidence.model_dump() == {
        "declared": True,
        "resolved": False,
        "required": False,
        "observed": False,
        "unresolved": ("lexical_nesting_only",),
    }
    assert result.outcome == "partial"


def test_an_exact_copy_without_a_role_is_not_required(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="ax" script="parent.x"/></generate></generate></setup>',
    )
    result = create_authoring_application(workspace_root=tmp_path).inspect_relationships()
    (rel,) = result.relationships
    assert (rel.mechanism, rel.evidence.required, rel.evidence.resolved) == ("exact_parent_copy", False, True)
    assert rel.acceptance_pointer is None and rel.parent_key_scope == "undeclared"
    assert result.outcome == "ready"


def test_a_copy_of_a_missing_parent_field_is_unresolved(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="ax" script="parent.nope"/></generate></generate></setup>',
    )
    (rel,) = create_authoring_application(workspace_root=tmp_path).inspect_relationships().relationships
    assert rel.evidence.unresolved == ("missing_parent_field",)


def test_a_role_with_a_missing_child_field_and_missing_product(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/></generate>'
        '<generate name="b" count="1"><key name="y" constant="1"/></generate></setup>',
        {
            "version": "5.0",
            "product_roles": [_fk("b", "nope", "a", "x"), _fk("ghost", "g", "a", "x"), _fk("b", "y", "ghost", "g")],
        },
    )
    first, second, third = create_authoring_application(workspace_root=tmp_path).inspect_relationships().relationships
    assert first.evidence.unresolved == ("missing_child_field",)
    assert second.evidence.unresolved == ("missing_child_product",)
    assert third.evidence.unresolved == ("missing_parent_product",)
    assert all(item.mechanism == "declared_foreign_key" for item in (first, second, third))


def test_duplicate_products_are_ambiguous(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/></generate>'
        '<generate name="a" count="1"><key name="x" constant="2"/></generate>'
        '<generate name="b" count="1"><key name="y" constant="1"/></generate>'
        '<generate name="b" count="1"><key name="y" constant="1"/></generate></setup>',
        {"version": "5.0", "product_roles": [_fk("b", "y", "a", "x")]},
    )
    (rel,) = create_authoring_application(workspace_root=tmp_path).inspect_relationships().relationships
    assert set(rel.evidence.unresolved) == {"ambiguous_child_product", "ambiguous_parent_product"}


def test_a_composite_identifier_is_reported_as_composite(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/><key name="z" constant="1"/></generate>'
        '<generate name="b" count="1"><key name="y" constant="1"/></generate></setup>',
        {"version": "5.0", "product_roles": [_identifier("a", "x", "z"), _fk("b", "y", "a", "x")]},
    )
    (rel,) = create_authoring_application(workspace_root=tmp_path).inspect_relationships().relationships
    assert rel.parent_key_scope == "composite"
    assert rel.evidence.resolved


def test_an_opaque_expression_beside_a_gap_is_named(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" script="parent.x + 1"/></generate></generate></setup>',
        {"version": "5.0", "product_roles": [_fk("b", "y", "a", "x")]},
    )
    result = create_authoring_application(workspace_root=tmp_path).inspect_relationships()
    (rel,) = result.relationships
    assert rel.evidence.unresolved == ("missing_exact_parent_copy", "opaque_expression")
    assert "opaque_expression" in {item.code for item in result.diagnostics}


def test_an_empty_project_is_rejected(tmp_path: Path) -> None:
    result = create_authoring_application(workspace_root=tmp_path).inspect_relationships()
    assert result.outcome == "rejected"
    assert not result.relationships


def test_an_unknown_product_is_reported() -> None:
    result = create_authoring_application(workspace_root=BUILDING_ROOMS).inspect_relationships("ghost")
    assert result.outcome == "partial"
    assert [item.code for item in result.diagnostics] == ["product_not_found"]
    assert not result.relationships


# --- encapsulation ---


def test_model_facts_stays_internal() -> None:
    assert "ModelFacts" not in authoring.__all__
    assert "ModelFacts" not in contracts.__all__
    assert {"ModelRelationshipsResult", "RelationshipEvidence", "SemanticRelationship"} <= set(contracts.__all__)


# --- review-round regressions ---


def _relationships(root: Path, xml: str, acceptance: dict[str, object] | None = None):  # type: ignore[no-untyped-def]
    _project(root, xml, acceptance)
    return create_authoring_application(workspace_root=root).inspect_relationships()


def test_duplicate_child_fields_are_ambiguous_never_the_first(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" script="parent.x"/><key name="y" constant="2"/></generate>'
        "</generate></setup>",
        {"version": "5.0", "product_roles": [_fk("b", "y", "a", "x")]},
    )
    (rel,) = result.relationships
    assert "ambiguous_child_field" in rel.evidence.unresolved
    assert not rel.evidence.resolved and result.outcome == "partial"
    assert rel.child_field_id is None


def test_same_line_siblings_keep_their_own_owner_and_nesting(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" script="parent.x"/></generate>'
        '<generate name="b" count="1"><key name="z" constant="2"/></generate></generate></setup>',
    )
    mechanisms = sorted(item.mechanism for item in result.relationships)
    assert mechanisms == ["exact_parent_copy", "lexical_nesting"]
    assert all("missing_child_field" not in item.evidence.unresolved for item in result.relationships)


def test_a_converted_parent_copy_is_not_an_unchanged_copy(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" script="parent.x" converter="UpperCaseConverter"/></generate>'
        "</generate></setup>",
    )
    (rel,) = result.relationships
    assert rel.mechanism == "exact_parent_copy"
    assert "transformed_parent_copy" in rel.evidence.unresolved
    assert not rel.evidence.resolved and result.outcome == "partial"


def test_an_unnamed_child_key_copy_stays_opaque(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key script="parent.x"/></generate></generate></setup>',
    )
    assert result.outcome == "partial"
    assert "opaque_expression" in {item.code for item in result.diagnostics}


def test_a_copy_resolves_for_a_parent_that_acceptance_cannot_name_uniquely(tmp_path: Path) -> None:
    _project(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><key name="y" script="parent.x"/></generate></generate>'
        '<generate name="a" count="1"><key name="x" constant="2"/></generate></setup>',
    )
    app = create_authoring_application(workspace_root=tmp_path)
    kinds = [item.kind for item in app.field_references("a", ("x",), declaration_id=_first_id(app)).references]
    assert kinds == ["parent_field_reference"]


def _first_id(app) -> str:  # type: ignore[no-untyped-def]
    overview = app.model_overview("a", identify=True)
    return overview.products[0].declaration_id


def test_listed_expectation_schema_keeps_typed_fields_and_omits_empty_targets() -> None:
    props = ReadyBuild.model_json_schema(mode="serialization")["$defs"]["ListedExpectation"]["properties"]
    assert {"origin", "kind", "subject", "field", "result", "target_subject", "target_field"} <= set(props)
    listed = ListedExpectation(
        origin="model",
        kind="exact_count",
        subject=ProductRowsSubject(product="a"),
        field=None,
        result=ExpectationResult.NOT_EVALUATED,
    )
    dumped = listed.model_dump()
    assert "target_subject" not in dumped and "target_field" not in dumped


def test_a_secondary_composite_component_reports_composite_scope(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/><key name="z" constant="1"/></generate>'
        '<generate name="b" count="1"><key name="y" constant="1"/></generate></setup>',
        {"version": "5.0", "product_roles": [_identifier("a", "x", "z"), _fk("b", "y", "a", "z")]},
    )
    (rel,) = result.relationships
    assert rel.parent_key_scope == "composite"


def test_a_list_scoped_foreign_key_is_not_missing_a_copy(tmp_path: Path) -> None:
    result = _relationships(
        tmp_path,
        '<setup><generate name="a" count="1"><key name="x" constant="1"/>'
        '<generate name="b" count="1"><list name="items"><key name="ref" constant="1"/></list></generate>'
        "</generate></setup>",
        {
            "version": "5.0",
            "product_roles": [
                {
                    "product": "b",
                    "list_field": "items",
                    "field": "ref",
                    "role": {"kind": "foreign_key", "parent_product": "a", "parent_field": "x"},
                }
            ],
        },
    )
    (rel,) = result.relationships
    assert "missing_exact_parent_copy" not in rel.evidence.unresolved
    assert rel.child_list_field == "items"
