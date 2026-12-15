# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import pytest

from datamimic_ce.engine.dsl.model.constraints import EXIST_COUNT, AllowedValuesWhen, Requires, ValidValues
from datamimic_ce.engine.dsl.model.validation import (
    ConstraintKind,
    check_element_constraints,
    declared_values,
    inspect_constraints,
)


def test_lint_collects_advice_and_engine_errors_while_compilation_fails_at_first_error() -> None:
    facts = (
        Requires("source", frozenset({"hint"}), lint_only=True),
        Requires("source", frozenset({"id"}), message="missing identifier"),
        ValidValues("mode", ("safe",)),
    )
    attributes = {"source": "", "mode": "bad"}
    failures = inspect_constraints("sample", attributes, facts)

    assert [(failure.kind, failure.lint_only) for failure in failures] == [
        (ConstraintKind.REQUIRES, True),
        (ConstraintKind.REQUIRES, False),
        (ConstraintKind.VALID_VALUES, False),
    ]
    assert failures[0].required == ("hint",)
    assert failures[2].options == ("safe",)
    with pytest.raises(ValueError, match="^missing identifier$"):
        check_element_constraints(attributes, facts)
    check_element_constraints({"source": "", "id": "", "mode": "safe"}, facts)


def test_dynamic_options_resolve_once_per_active_gate_and_refresh_on_next_inspection() -> None:
    calls = []

    def options() -> set[str]:
        calls.append(True)
        return {"A"} if len(calls) == 1 else {"B"}

    facts = (AllowedValuesWhen("mode", options, "enabled", when_true=True, unless=frozenset({"override"})),)
    attributes = {"mode": "B", "enabled": "yes"}
    for inactive in ({"enabled": "no"}, {"override": ""}):
        assert not inspect_constraints("sample", {**attributes, **inactive}, facts)
    assert not calls
    (failure,) = inspect_constraints("sample", attributes, facts)
    assert failure.options == ("A",)
    assert len(calls) == 1
    assert not inspect_constraints("sample", attributes, facts)
    assert len(calls) == 2


def test_empty_domain_is_distinct_from_an_undeclared_domain() -> None:
    facts = (ValidValues("mode", ()),)
    assert declared_values(facts, "other") is None
    domain = declared_values(facts, "mode")
    assert domain is not None and not domain.values


@pytest.mark.parametrize("target", ["db.clear", "db.drop()"])
def test_one_time_operations_and_row_targets_share_inspection_and_compile_count_rules(target: str) -> None:
    facts = (EXIST_COUNT,)
    assert not inspect_constraints("generate", {"target": target}, facts)
    check_element_constraints({"target": target}, facts)
    rows = {"target": "db"}
    (failure,) = inspect_constraints("generate", rows, facts)
    assert failure.kind is ConstraintKind.COUNT_REQUIRED
    with pytest.raises(ValueError) as error:
        check_element_constraints(rows, facts)
    assert str(error.value) == failure.message
