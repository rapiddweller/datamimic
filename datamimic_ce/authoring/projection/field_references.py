# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project explicit acceptance references without executing expressions."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal

from lxml import etree

from datamimic_ce.authoring.domain.field_references import FieldReference, FieldReferencesResult
from datamimic_ce.authoring.domain.model_overview import OverviewDiagnostic, OverviewLocation
from datamimic_ce.authoring.projection.model_overview import model_overview

if TYPE_CHECKING:
    from datamimic_ce.authoring.ports import ProjectFiles


def field_references(
    files: ProjectFiles, exporters: frozenset[str], product: str, field_path: tuple[str, ...]
) -> FieldReferencesResult:
    documents: list[tuple[str, etree._Element]] = []
    acceptance: list[bytes] = []
    overview = model_overview(files, exporters, product, documents_out=documents, acceptance_out=acceptance)
    diagnostics = [
        d
        for d in overview.diagnostics
        if d.code
        in {
            "include_cycle",
            "include_limit",
            "unknown_include",
            "unreadable_descriptor",
            "unknown_descriptor_root",
            "unknown_product_name",
            "unknown_field_name",
            "acceptance_unavailable",
        }
    ]
    products = [item for item in overview.products if item.name == product]
    declarations = [field for item in products for field in item.fields or () if field.path == (product, *field_path)]
    if len(products) > 1 or len(declarations) > 1:
        diagnostics.append(OverviewDiagnostic(code="ambiguous_field"))
    elif not declarations:
        diagnostics.append(OverviewDiagnostic(code="field_not_found"))
    if not field_path:
        diagnostics.append(OverviewDiagnostic(code="invalid_field_path"))
    if len(products) != 1 or len(declarations) != 1 or not field_path:
        return FieldReferencesResult(
            outcome="rejected", product=product, field_path=field_path, diagnostics=tuple(diagnostics)
        )

    references: list[FieldReference] = []
    acceptance_location = OverviewLocation(file="acceptance/build.json")

    def add(kind: Literal["product_role", "foreign_key_parent", "expectation"], pointer: str) -> None:
        references.append(FieldReference(kind=kind, location=acceptance_location, pointer=pointer))

    def matches(subject: object, name: object) -> bool:
        if not isinstance(subject, dict):
            return False
        owner = subject.get("child_product") if subject.get("kind") == "per_parent" else subject.get("product")
        path = ((subject["list_field"],) if subject.get("list_field") else ()) + ((name,) if name else ())
        return owner == product and path == field_path

    def check_subject(subject: object, pointer: str) -> None:
        if isinstance(subject, dict) and subject.get("kind") == "declared_sink":
            diagnostic = OverviewDiagnostic(code="unresolved_sink", location=acceptance_location)
            if diagnostic not in diagnostics:
                diagnostics.append(diagnostic)
        if (
            isinstance(subject, dict)
            and subject.get("list_field")
            and matches({**subject, "list_field": None}, subject["list_field"])
        ):
            add("expectation", pointer + "/list_field")

    def check_expectation(exp: object, pointer: str) -> None:
        if not isinstance(exp, dict):
            return
        subject = exp.get("subject")
        check_subject(subject, pointer + "/subject")
        for key in ("field", "group_by", "equals_field"):
            if matches(subject, exp.get(key)):
                add("expectation", pointer + "/" + key)
        for i, value in enumerate(exp.get("order_by", ())):
            if matches(subject, value):
                add("expectation", f"{pointer}/order_by/{i}")
        for side in ("child", "parent"):
            selection = exp.get(side)
            if isinstance(selection, dict):
                check_subject(selection.get("subject"), f"{pointer}/{side}/subject")
                if matches(selection.get("subject"), selection.get("field")):
                    add("expectation", f"{pointer}/{side}/field")
        ref = exp.get("reference")
        if isinstance(ref, dict):
            ref_subject = ref.get("subject", ref)
            check_subject(ref_subject, pointer + "/reference" + ("/subject" if "subject" in ref else ""))
            for key in ("key", "field"):
                if matches(ref_subject, ref.get(key)):
                    add("expectation", f"{pointer}/reference/{key}")
            for key in ("reference_key", "count_field"):
                if matches(ref_subject, exp.get(key)):
                    add("expectation", f"{pointer}/{key}")
        if exp.get("kind") == "row_condition" and (
            not isinstance(subject, dict) or subject.get("kind") == "declared_sink" or subject.get("product") == product
        ):
            diagnostic = OverviewDiagnostic(code="opaque_expression", location=acceptance_location)
            if diagnostic not in diagnostics:
                diagnostics.append(diagnostic)

    if acceptance:
        data = json.loads(acceptance[0])
        for i, role in enumerate(data.get("product_roles", [])):
            prefix = f"/product_roles/{i}"
            if matches(role, role.get("field")):
                add("product_role", prefix + "/field")
            if role.get("product") == product and role.get("list_field") and field_path == (role["list_field"],):
                add("product_role", prefix + "/list_field")
            detail = role.get("role", {})
            if (
                detail.get("kind") == "foreign_key"
                and detail.get("parent_product") == product
                and field_path == (detail.get("parent_field"),)
            ):
                add("foreign_key_parent", prefix + "/role/parent_field")
            for j, name in enumerate(detail.get("additional_fields", [])):
                if matches(role, name):
                    add("product_role", f"{prefix}/role/additional_fields/{j}")
        for i, exp in enumerate(data.get("expectations", [])):
            check_expectation(exp, f"/expectations/{i}")
        for i, req in enumerate(data.get("acceptance_requirements", [])):
            check_expectation(req.get("expectation"), f"/acceptance_requirements/{i}/expectation")

    # Expressions may contain references that cannot safely be resolved syntactically.
    for uri, root in documents:
        for node in root.iter():
            if any(key in node.attrib for key in ("script", "condition", "where")) or any(
                "{" in value or "}" in value for value in node.attrib.values()
            ):
                diagnostics.append(
                    OverviewDiagnostic(
                        code="opaque_expression", location=OverviewLocation(file=uri, line=node.sourceline)
                    )
                )
                break
    return FieldReferencesResult(
        outcome="partial" if diagnostics else "ready",
        product=product,
        field_path=field_path,
        declaration=declarations[0],
        references=tuple(references),
        diagnostics=tuple(diagnostics),
    )
