# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve declared checks, roles and field paths together, preserving their source pointers."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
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
    RowConditionFact,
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


def _checks(
    exp: ExpectationIntent, checks: dict[str, list[OverviewCheck]], diagnostics: list[OverviewDiagnostic]
) -> None:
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


@dataclass(slots=True)
class _ProductReferences:
    """Keep only paths for one product and report each unresolved cause once."""

    product: str | None
    references: dict[tuple[str, ...], list[FieldReference]] = field(default_factory=dict, init=False)
    diagnostics: list[OverviewDiagnostic] = field(default_factory=list, init=False)

    def unresolved(self, code: Literal["unresolved_sink", "opaque_expression"]) -> None:
        gap = OverviewDiagnostic(code=code, location=ACCEPTANCE_LOCATION)
        if gap not in self.diagnostics:
            self.diagnostics.append(gap)

    def add(self, path: tuple[str, ...], kind: ReferenceKind, pointer: str) -> None:
        if self.product is not None and path[0] != self.product:
            return
        self.references.setdefault(path, []).append(
            FieldReference(kind=kind, location=ACCEPTANCE_LOCATION, pointer=pointer)
        )

    def subject_path(self, subject: ExpectationSubject, pointer: str) -> tuple[str, ...] | None:
        if isinstance(subject, DeclaredSinkRowsSubject):
            self.unresolved("unresolved_sink")
            return None
        if isinstance(subject, PerParentRowsSubject):
            return (subject.child_product,)
        if subject.list_field:
            path = (subject.product, subject.list_field)
            self.add(path, "expectation", pointer + "/list_field")
            return path
        return (subject.product,)

    def _group_sum_references(self, exp: GroupSumExpectation, pointer: str, prefix: tuple[str, ...] | None) -> None:
        if prefix:
            self.add((*prefix, exp.group_by), "expectation", pointer + "/group_by")
            if exp.equals_field is not None:
                self.add((*prefix, exp.equals_field), "expectation", pointer + "/equals_field")
        if exp.reference is not None:
            ref = exp.reference
            other = self.subject_path(ref.subject, pointer + "/reference/subject")
            if other:
                self.add((*other, ref.key), "expectation", pointer + "/reference/key")
                self.add((*other, ref.field), "expectation", pointer + "/reference/field")

    def expectation(self, exp: ExpectationIntent, pointer: str) -> None:
        if isinstance(exp, ForeignKeyExpectation):
            self._foreign_key(exp, pointer)
            return
        prefix = self.subject_path(exp.subject, pointer + "/subject")
        if isinstance(exp, GroupCountExpectation):
            self._group_count_references(exp, pointer, prefix)
            return
        checked_field = expectation_field(exp)
        if prefix and checked_field is not None:
            self.add((*prefix, checked_field), "expectation", pointer + "/field")
        if isinstance(exp, GroupSumExpectation):
            self._group_sum_references(exp, pointer, prefix)
        elif isinstance(exp, RunningBalanceExpectation) and prefix:
            if exp.group_by is not None:
                self.add((*prefix, exp.group_by), "expectation", pointer + "/group_by")
            for i, value in enumerate(exp.order_by):
                self.add((*prefix, value), "expectation", f"{pointer}/order_by/{i}")
        elif isinstance(exp, RowConditionExpectation) and (
            isinstance(exp.subject, DeclaredSinkRowsSubject) or exp.subject.product == self.product
        ):
            self.unresolved("opaque_expression")

    def _group_count_references(self, exp: GroupCountExpectation, pointer: str, prefix: tuple[str, ...] | None) -> None:
        if prefix:
            self.add((*prefix, exp.group_by), "expectation", pointer + "/group_by")
        other = self.subject_path(exp.reference, pointer + "/reference")
        if other:
            self.add((*other, exp.reference_key), "expectation", pointer + "/reference_key")
            self.add((*other, exp.count_field), "expectation", pointer + "/count_field")

    def _foreign_key(self, exp: ForeignKeyExpectation, pointer: str) -> None:
        for side, selection in (("child", exp.child), ("parent", exp.parent)):
            prefix = self.subject_path(selection.subject, f"{pointer}/{side}/subject")
            if prefix:
                self.add((*prefix, selection.field), "expectation", f"{pointer}/{side}/field")


def _roles(
    request: BuildRequestV5,
    refs: _ProductReferences,
    foreign_keys: list[DeclaredForeignKey],
    identifiers: list[DeclaredIdentifier],
) -> list[OverviewDiagnostic]:
    diagnostics: list[OverviewDiagnostic] = []
    for i, role in enumerate(request.product_roles):
        pointer = f"/product_roles/{i}"
        scope = (role.product, role.list_field) if role.list_field else (role.product,)
        refs.add((*scope, role.field), "product_role", pointer + "/field")
        if role.list_field:
            refs.add(scope, "product_role", pointer + "/list_field")
        names = [role.product, role.field]
        detail = role.role
        if isinstance(detail, IdentifierRole):
            for j, name in enumerate(detail.additional_fields):
                refs.add((*scope, name), "product_role", f"{pointer}/role/additional_fields/{j}")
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
            names.extend((detail.parent_product, detail.parent_field))
            refs.add((detail.parent_product, detail.parent_field), "foreign_key_parent", pointer + "/role/parent_field")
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
        if any(declared_name(value) is None for value in names):
            diagnostics.append(OverviewDiagnostic(code="invalid_role", location=ACCEPTANCE_LOCATION))
    return diagnostics


def _expectations(request: BuildRequestV5) -> Iterator[tuple[ExpectationIntent, str]]:
    for i, exp in enumerate(request.expectations):
        yield exp, f"/expectations/{i}"
    for i, req in enumerate(request.acceptance_requirements):
        yield req.expectation, f"/acceptance_requirements/{i}/expectation"


def acceptance_facts(
    request: BuildRequestV5 | None,
    *,
    field_product: str | None,
    collect_row_conditions: bool = False,
) -> AcceptanceFacts:
    checks: dict[str, list[OverviewCheck]] = {}
    refs = _ProductReferences(field_product)
    diagnostics: list[OverviewDiagnostic] = []
    foreign_keys: list[DeclaredForeignKey] = []
    identifiers: list[DeclaredIdentifier] = []
    row_conditions: list[RowConditionFact] = []

    if request is not None:
        # Roles precede expectations in the reference index, but their diagnostics follow the checks.
        role_diagnostics = _roles(request, refs, foreign_keys, identifiers)
        for exp, pointer in _expectations(request):
            _checks(exp, checks, diagnostics)
            if (
                collect_row_conditions
                and isinstance(exp, RowConditionExpectation)
                and not isinstance(exp.subject, DeclaredSinkRowsSubject)
            ):
                subject_product = exp.subject.product
                if declared_name(subject_product) is not None:
                    row_conditions.append(
                        RowConditionFact(product=subject_product, condition=exp.condition, pointer=pointer)
                    )
            if field_product is None and not collect_row_conditions:
                continue
            refs.expectation(exp, pointer)
        diagnostics.extend(role_diagnostics)
    return AcceptanceFacts(
        checks=MappingProxyType({key: tuple(values) for key, values in checks.items()}),
        references=MappingProxyType({key: tuple(values) for key, values in refs.references.items()}),
        diagnostics=tuple(diagnostics),
        reference_diagnostics=tuple(refs.diagnostics),
        foreign_keys=tuple(foreign_keys),
        identifiers=tuple(identifiers),
        row_conditions=tuple(row_conditions),
    )
