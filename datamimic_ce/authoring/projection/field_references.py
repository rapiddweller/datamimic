# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Project explicit acceptance references without executing expressions."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from lxml import etree

from datamimic_ce.authoring.domain.expectations import (
    DeclaredSinkRowsSubject,
    ExpectationIntent,
    ExpectationSubject,
    ForeignKeyExpectation,
    GroupCountExpectation,
    GroupSumExpectation,
    PerParentRowsSubject,
    ProductRowsSubject,
    RowConditionExpectation,
    RunningBalanceExpectation,
    expectation_field,
)
from datamimic_ce.authoring.domain.field_references import FieldReference, FieldReferencesResult
from datamimic_ce.authoring.domain.model_overview import OverviewDiagnostic, OverviewLocation
from datamimic_ce.authoring.domain.proof import ForeignKeyRole, IdentifierRole
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.authoring.projection.model_overview import model_overview

if TYPE_CHECKING:
    from datamimic_ce.authoring.ports import ProjectFiles

_MAX_AMBIGUITY_LOCATIONS = 20


def field_references(
    files: ProjectFiles, exporters: frozenset[str], product: str, field_path: tuple[str, ...]
) -> FieldReferencesResult:
    documents: list[tuple[str, etree._Element]] = []
    acceptance: list[BuildRequestV5] = []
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
            "unresolved_field_shape",
            "acceptance_unavailable",
        }
    ]
    products = [item for item in overview.products if item.name == product]
    declarations = [field for item in products for field in item.fields or () if field.path == (product, *field_path)]
    if len(products) > 1 or len(declarations) > 1:
        candidates = products if len(products) > 1 else declarations
        locations = list(dict.fromkeys((item.location.file, item.location.line) for item in candidates))
        diagnostics.extend(
            OverviewDiagnostic(code="ambiguous_field", location=OverviewLocation(file=file, line=line))
            for file, line in locations[:_MAX_AMBIGUITY_LOCATIONS]
        )
        if len(locations) > _MAX_AMBIGUITY_LOCATIONS:
            diagnostics.append(
                OverviewDiagnostic(code="ambiguous_field", message=f"{len(locations)} candidate locations in total.")
            )
    elif not declarations:
        diagnostics.append(OverviewDiagnostic(code="field_not_found"))
        diagnostics.extend(
            OverviewDiagnostic(code="unresolved_source_fields", location=item.location)
            for item in products
            if item.source.kind != "none"
        )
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

    def matches(subject: ExpectationSubject, name: str | None) -> bool:
        if isinstance(subject, DeclaredSinkRowsSubject) or name is None:
            return False
        if isinstance(subject, PerParentRowsSubject):
            return subject.child_product == product and field_path == (name,)
        path = ((subject.list_field,) if subject.list_field else ()) + (name,)
        return subject.product == product and path == field_path

    def check_subject(subject: ExpectationSubject, pointer: str) -> None:
        if isinstance(subject, DeclaredSinkRowsSubject):
            diagnostic = OverviewDiagnostic(code="unresolved_sink", location=acceptance_location)
            if diagnostic not in diagnostics:
                diagnostics.append(diagnostic)
        elif (
            isinstance(subject, ProductRowsSubject)
            and subject.list_field
            and subject.product == product
            and field_path == (subject.list_field,)
        ):
            add("expectation", pointer + "/list_field")

    def check_expectation(exp: ExpectationIntent, pointer: str) -> None:
        if isinstance(exp, ForeignKeyExpectation):
            for side, selection in (("child", exp.child), ("parent", exp.parent)):
                check_subject(selection.subject, f"{pointer}/{side}/subject")
                if matches(selection.subject, selection.field):
                    add("expectation", f"{pointer}/{side}/field")
            return
        subject = exp.subject
        check_subject(subject, pointer + "/subject")
        field = expectation_field(exp)
        field_key = "group_by" if isinstance(exp, GroupCountExpectation) else "field"
        if matches(subject, field):
            add("expectation", f"{pointer}/{field_key}")
        if isinstance(exp, GroupSumExpectation):
            for key, value in (("group_by", exp.group_by), ("equals_field", exp.equals_field)):
                if matches(subject, value):
                    add("expectation", f"{pointer}/{key}")
            if exp.reference is not None:
                ref = exp.reference
                check_subject(ref.subject, pointer + "/reference/subject")
                for key, value in (("key", ref.key), ("field", ref.field)):
                    if matches(ref.subject, value):
                        add("expectation", f"{pointer}/reference/{key}")
        elif isinstance(exp, GroupCountExpectation):
            check_subject(exp.reference, pointer + "/reference")
            for key, value in (("reference_key", exp.reference_key), ("count_field", exp.count_field)):
                if matches(exp.reference, value):
                    add("expectation", f"{pointer}/{key}")
        elif isinstance(exp, RunningBalanceExpectation):
            if matches(subject, exp.group_by):
                add("expectation", pointer + "/group_by")
            for i, value in enumerate(exp.order_by):
                if matches(subject, value):
                    add("expectation", f"{pointer}/order_by/{i}")
        elif isinstance(exp, RowConditionExpectation) and (
            isinstance(exp.subject, DeclaredSinkRowsSubject) or exp.subject.product == product
        ):
            diagnostic = OverviewDiagnostic(code="opaque_expression", location=acceptance_location)
            if diagnostic not in diagnostics:
                diagnostics.append(diagnostic)

    if acceptance:
        request = acceptance[0]
        for i, role in enumerate(request.product_roles):
            prefix = f"/product_roles/{i}"
            subject = ProductRowsSubject(product=role.product, list_field=role.list_field)
            if matches(subject, role.field):
                add("product_role", prefix + "/field")
            if role.product == product and role.list_field and field_path == (role.list_field,):
                add("product_role", prefix + "/list_field")
            detail = role.role
            if (
                isinstance(detail, ForeignKeyRole)
                and detail.parent_product == product
                and field_path == (detail.parent_field,)
            ):
                add("foreign_key_parent", prefix + "/role/parent_field")
            if isinstance(detail, IdentifierRole):
                for j, name in enumerate(detail.additional_fields):
                    if matches(subject, name):
                        add("product_role", f"{prefix}/role/additional_fields/{j}")
        for i, exp in enumerate(request.expectations):
            check_expectation(exp, f"/expectations/{i}")
        for i, req in enumerate(request.acceptance_requirements):
            check_expectation(req.expectation, f"/acceptance_requirements/{i}/expectation")

    # Expressions may contain references that cannot safely be resolved syntactically.
    for uri, root in documents:
        for node in root.iter():
            if (
                node.tag == "execute"
                or (node.tag == "variable" and "source" in node.attrib)
                or any(
                    key in node.attrib
                    for key in (
                        "script",
                        "condition",
                        "where",
                        "string",
                        "defaultValue",
                        "sourceScripted",
                        "selector",
                        "iterationSelector",
                    )
                )
                or any("(" in node.get(key, "") for key in ("generator", "converter"))
                or any("{" in value or "}" in value for value in node.attrib.values())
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
