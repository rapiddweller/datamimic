# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Acceptance reference pointers address the original persisted document."""

import json
from pathlib import Path

from datamimic_ce.authoring import create_authoring_application


def test_pointers_resolve_for_each_side_and_list_scope(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup><generate name="rows" count="1"><key name="id" constant="x"/>'
        '<nestedKey name="items" type="list" count="1"><key name="id" constant="x"/>'
        '</nestedKey></generate><generate name="parents" count="1">'
        '<key name="id" constant="x"/></generate></setup>',
        encoding="utf-8",
    )
    subject = {"kind": "product", "product": "rows", "list_field": "items"}
    parent = {"kind": "product", "product": "parents"}
    fk = {
        "kind": "foreign_key",
        "child": {"subject": subject, "field": "id"},
        "parent": {"subject": parent, "field": "id"},
    }
    data = {
        "version": "5.0",
        "product_roles": [
            {
                "product": "rows",
                "list_field": "items",
                "field": "id",
                "role": {"kind": "foreign_key", "parent_product": "parents", "parent_field": "id"},
            }
        ],
        "expectations": [fk],
        "acceptance_requirements": [{"origin": "caller", "expectation": fk}],
    }
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance" / "build.json").write_text(json.dumps(data), encoding="utf-8")
    app = create_authoring_application(workspace_root=tmp_path)
    expected = {
        ("rows", ("items",)): {
            "/product_roles/0/list_field",
            "/expectations/0/child/subject/list_field",
            "/acceptance_requirements/0/expectation/child/subject/list_field",
        },
        ("rows", ("items", "id")): {
            "/product_roles/0/field",
            "/expectations/0/child/field",
            "/acceptance_requirements/0/expectation/child/field",
        },
        ("parents", ("id",)): {
            "/product_roles/0/role/parent_field",
            "/expectations/0/parent/field",
            "/acceptance_requirements/0/expectation/parent/field",
        },
        ("rows", ("id",)): set(),
    }
    for (product, path), pointers in expected.items():
        result = app.field_references(product, path)
        assert {ref.pointer for ref in result.references} == pointers
        for pointer in pointers:
            value = data
            for part in pointer.lstrip("/").split("/"):
                value = value[int(part)] if isinstance(value, list) else value[part]
            assert value == path[-1]
