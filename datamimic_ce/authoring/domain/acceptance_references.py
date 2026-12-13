# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve declared checks, roles and field paths together, preserving their source pointers."""

from __future__ import annotations

from types import MappingProxyType
from typing import Literal

from datamimic_ce.authoring.domain.expectations import (
    DeclaredSinkRowsSubject,
    ExpectationIntent,
    ExpectationSubject,
    ForeignKeyExpectation,
    GroupCountExpectation,
    GroupSumExpectation,
    PerParentRowsSubject,
    RowConditionExpectation,
    RunningBalanceExpectation,
    expectation_field,
    expectation_subjects,
)
from datamimic_ce.authoring.domain.field_references import FieldReference, ReferenceKind
from datamimic_ce.authoring.domain.model_facts import (
    AcceptanceFacts,
    DeclaredForeignKey,
    DeclaredIdentifier,
    declared_name,
)
from datamimic_ce.authoring.domain.model_overview import (
    OverviewCheck,
    OverviewDiagnostic,
    OverviewLocation,
)
from datamimic_ce.authoring.domain.proof import ForeignKeyRole, IdentifierRole
from datamimic_ce.authoring.domain.requests import PROJECT_ACCEPTANCE_PATH, BuildRequestV5

ACCEPTANCE_LOCATION = OverviewLocation(file=PROJECT_ACCEPTANCE_PATH.as_posix())


def acceptance_facts(request: BuildRequestV5 | None, *, field_product: str | None) -> AcceptanceFacts:
    checks: dict[str, list[OverviewCheck]] = {}
    references: dict[tuple[str, ...], list[FieldReference]] = {}
    diagnostics: list[OverviewDiagnostic] = []
    reference_diagnostics: list[OverviewDiagnostic] = []
    foreign_keys: list[DeclaredForeignKey] = []
    identifiers: list[DeclaredIdentifier] = []

    def unresolved(code: Literal["unresolved_sink", "opaque_expression"]) -> None:
        gap = OverviewDiagnostic(code=code, location=ACCEPTANCE_LOCATION)
        if gap not in reference_diagnostics:
            reference_diagnostics.append(gap)

    def add(path: tuple[str, ...], kind: ReferenceKind, pointer: str) -> None:
        if path[0] != field_product:
            return
        references.setdefault(path, []).append(FieldReference(kind=kind, location=ACCEPTANCE_LOCATION, pointer=pointer))

    def subject_path(subject: ExpectationSubject, pointer: str) -> tuple[str, ...] | None:
        if isinstance(subject, DeclaredSinkRowsSubject):
            unresolved("unresolved_sink")
            return None
        if isinstance(subject, PerParentRowsSubject):
            return (subject.child_product,)
        if subject.list_field:
            path = (subject.product, subject.list_field)
            add(path, "expectation", pointer + "/list_field")
            return path
        return (subject.product,)

    def expectation(exp: ExpectationIntent, pointer: str) -> None:
        products = dict.fromkeys(
            subject.child_product if isinstance(subject, PerParentRowsSubject) else subject.product
            for subject in expectation_subjects(exp)
            if not isinstance(subject, DeclaredSinkRowsSubject)
        )
        for product in products:
            if declared_name(product) is None:
                diagnostics.append(OverviewDiagnostic(code="unknown_acceptance_subject"))
            else:
                checks.setdefault(product, []).append(OverviewCheck(kind=str(exp.kind)))
        if field_product is None:
            return
        if isinstance(exp, ForeignKeyExpectation):
            for side, selection in (("child", exp.child), ("parent", exp.parent)):
                prefix = subject_path(selection.subject, f"{pointer}/{side}/subject")
                if prefix:
                    add((*prefix, selection.field), "expectation", f"{pointer}/{side}/field")
            return
        prefix = subject_path(exp.subject, pointer + "/subject")
        field = expectation_field(exp)
        if prefix and field is not None:
            key = "group_by" if isinstance(exp, GroupCountExpectation) else "field"
            add((*prefix, field), "expectation", f"{pointer}/{key}")
        if isinstance(exp, GroupSumExpectation):
            if prefix:
                add((*prefix, exp.group_by), "expectation", pointer + "/group_by")
                if exp.equals_field is not None:
                    add((*prefix, exp.equals_field), "expectation", pointer + "/equals_field")
            if exp.reference is not None:
                ref = exp.reference
                other = subject_path(ref.subject, pointer + "/reference/subject")
                if other:
                    add((*other, ref.key), "expectation", pointer + "/reference/key")
                    add((*other, ref.field), "expectation", pointer + "/reference/field")
        elif isinstance(exp, GroupCountExpectation):
            other = subject_path(exp.reference, pointer + "/reference")
            if other:
                add((*other, exp.reference_key), "expectation", pointer + "/reference_key")
                add((*other, exp.count_field), "expectation", pointer + "/count_field")
        elif isinstance(exp, RunningBalanceExpectation) and prefix:
            if exp.group_by is not None:
                add((*prefix, exp.group_by), "expectation", pointer + "/group_by")
            for i, value in enumerate(exp.order_by):
                add((*prefix, value), "expectation", f"{pointer}/order_by/{i}")
        elif isinstance(exp, RowConditionExpectation) and (
            isinstance(exp.subject, DeclaredSinkRowsSubject) or exp.subject.product == field_product
        ):
            unresolved("opaque_expression")

    if request is not None:
        role_diagnostics: list[OverviewDiagnostic] = []
        for i, role in enumerate(request.product_roles):
            pointer = f"/product_roles/{i}"
            scope = (role.product, role.list_field) if role.list_field else (role.product,)
            add((*scope, role.field), "product_role", pointer + "/field")
            if role.list_field:
                add(scope, "product_role", pointer + "/list_field")
            detail = role.role
            if isinstance(detail, IdentifierRole):
                for j, name in enumerate(detail.additional_fields):
                    add((*scope, name), "product_role", f"{pointer}/role/additional_fields/{j}")
                identifiers.append(
                    DeclaredIdentifier(
                        product=role.product,
                        field=role.field,
                        list_field=role.list_field,
                        additional_fields=detail.additional_fields,
                        pointer=pointer,
                    )
                )
            if isinstance(detail, ForeignKeyRole):
                add((detail.parent_product, detail.parent_field), "foreign_key_parent", pointer + "/role/parent_field")
                foreign_keys.append(
                    DeclaredForeignKey(
                        product=role.product,
                        field=role.field,
                        list_field=role.list_field,
                        parent_product=detail.parent_product,
                        parent_field=detail.parent_field,
                        pointer=pointer,
                    )
                )
            if any(declared_name(value) is None for value in (role.product, role.field)) or (
                isinstance(detail, ForeignKeyRole)
                and any(declared_name(value) is None for value in (detail.parent_product, detail.parent_field))
            ):
                role_diagnostics.append(OverviewDiagnostic(code="invalid_role", location=ACCEPTANCE_LOCATION))
        for i, exp in enumerate(request.expectations):
            expectation(exp, f"/expectations/{i}")
        for i, req in enumerate(request.acceptance_requirements):
            expectation(req.expectation, f"/acceptance_requirements/{i}/expectation")
        diagnostics.extend(role_diagnostics)
    return AcceptanceFacts(
        checks=MappingProxyType({key: tuple(values) for key, values in checks.items()}),
        references=MappingProxyType({key: tuple(values) for key, values in references.items()}),
        diagnostics=tuple(diagnostics),
        reference_diagnostics=tuple(reference_diagnostics),
        foreign_keys=tuple(foreign_keys),
        identifiers=tuple(identifiers),
    )
