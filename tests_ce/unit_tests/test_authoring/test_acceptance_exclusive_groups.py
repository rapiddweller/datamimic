# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Build and the published acceptance schema agree on the exclusive field groups of per_parent_count (count, or
min and max) and group_sum (equals_field, or reference), also for explicit nulls (#852). Each document is
accepted by Build, by the published BuildRequestV5 schema and by the expectation reference schema, or by none."""

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, TypeAdapter, ValidationError

from datamimic_ce.authoring.domain.expectations import (
    ExpectationIntent,
    PerParentCountExpectation,
    _ExclusiveGroupsModel,
    _publish_exclusive_groups,
)
from datamimic_ce.authoring.domain.requests import BuildRequestV5

_PER_PARENT = {"kind": "per_parent", "parent_product": "customers", "child_product": "orders"}
_LEDGER = {"kind": "product", "product": "ledger_lines"}
_REFERENCE = {"subject": {"kind": "product", "product": "budgets"}, "key": "entry_id", "field": "limit_cents"}


def _per_parent(**values: object) -> dict[str, object]:
    return {"kind": "per_parent_count", "subject": _PER_PARENT, **values}


def _group_sum(**values: object) -> dict[str, object]:
    return {"kind": "group_sum", "subject": _LEDGER, "group_by": "entry_id", "field": "debit_cents", **values}


_CASES = [
    # per_parent_count: {count only, count null + bounds, bounds only, count + bounds, all null, nothing}
    pytest.param(_per_parent(count=3), True, id="count-only"),
    pytest.param(_per_parent(count=3, min=None, max=None), True, id="count-with-null-bounds"),
    pytest.param(_per_parent(count=None, min=1), True, id="null-count-with-min"),
    pytest.param(_per_parent(count=None, max=5), True, id="null-count-with-max"),
    pytest.param(_per_parent(count=None, min=1, max=5), True, id="null-count-with-bounds"),
    pytest.param(_per_parent(min=1, max=5), True, id="bounds-only"),
    pytest.param(_per_parent(min=1), True, id="min-only"),
    pytest.param(_per_parent(max=5, min=None), True, id="max-with-null-min"),
    pytest.param(_per_parent(count=3, min=1), False, id="count-and-min"),
    pytest.param(_per_parent(count=3, max=5), False, id="count-and-max"),
    pytest.param(_per_parent(count=3, min=1, max=5), False, id="count-and-bounds"),
    pytest.param(_per_parent(count=None), False, id="null-count-alone"),
    pytest.param(_per_parent(count=None, min=None, max=None), False, id="all-null"),
    pytest.param(_per_parent(min=None, max=None), False, id="null-bounds-alone"),
    pytest.param(_per_parent(), False, id="nothing"),
    pytest.param(_per_parent(count=-1), False, id="negative-count"),
    pytest.param(_per_parent(count=None, min=-1), False, id="null-count-negative-min"),
    # group_sum: {equals_field only, null + reference, reference only, both, all null, nothing}
    pytest.param(_group_sum(equals_field="credit_cents"), True, id="equals-only"),
    pytest.param(_group_sum(equals_field="credit_cents", reference=None), True, id="equals-with-null-reference"),
    pytest.param(_group_sum(equals_field=None, reference=_REFERENCE), True, id="null-equals-with-reference"),
    pytest.param(_group_sum(reference=_REFERENCE), True, id="reference-only"),
    pytest.param(_group_sum(equals_field="credit_cents", reference=_REFERENCE), False, id="equals-and-reference"),
    pytest.param(_group_sum(equals_field=None, reference=None), False, id="group-sum-all-null"),
    pytest.param(_group_sum(equals_field=None), False, id="null-equals-alone"),
    pytest.param(_group_sum(), False, id="group-sum-nothing"),
    pytest.param(_group_sum(equals_field=""), False, id="empty-equals"),
]


def _accepted_by_build(document: dict[str, object]) -> bool:
    try:
        BuildRequestV5.model_validate(document)
    except ValidationError:
        return False
    return True


@pytest.mark.parametrize(("expectation", "accepted"), _CASES)
def test_build_and_the_published_schema_agree_on_exclusive_groups(expectation: dict, accepted: bool) -> None:
    document = {"version": "5.0", "expectations": [expectation]}
    published = Draft202012Validator(BuildRequestV5.model_json_schema())
    reference = Draft202012Validator(TypeAdapter(ExpectationIntent).json_schema())

    verdicts = (_accepted_by_build(document), published.is_valid(document), reference.is_valid(expectation))

    assert verdicts == (accepted,) * 3


@pytest.mark.parametrize(
    "expectation",
    [_per_parent(count=3), _per_parent(min=1, max=5), _per_parent(max=5), _group_sum(reference=_REFERENCE)],
)
def test_a_default_json_dump_with_explicit_nulls_validates_against_the_published_schema(expectation: dict) -> None:
    dumped = BuildRequestV5.model_validate({"version": "5.0", "expectations": [expectation]}).model_dump(mode="json")

    assert None in dumped["expectations"][0].values()
    Draft202012Validator(BuildRequestV5.model_json_schema()).validate(dumped)


def test_range_order_is_the_one_rule_the_schema_cannot_state() -> None:
    """JSON Schema cannot compare two values, so min > max passes the schema and only Build rejects it."""
    document = {"version": "5.0", "expectations": [_per_parent(min=5, max=1)]}

    assert Draft202012Validator(BuildRequestV5.model_json_schema()).is_valid(document)
    assert not _accepted_by_build(document)


def test_the_presence_only_schema_of_before_disagrees_with_build() -> None:
    """Negative control: the presence-only alternatives that #852 replaced accept a null count alone and refuse a
    null count beside min, the two disagreements this file guards against."""
    schema = PerParentCountExpectation.model_json_schema()
    schema.pop("oneOf")
    schema["allOf"] = [
        {"anyOf": [{"required": ["count"]}, {"required": ["min"]}, {"required": ["max"]}]},
        {"not": {"required": ["count", "min"]}},
        {"not": {"required": ["count", "max"]}},
    ]
    presence_only = Draft202012Validator(schema)

    assert presence_only.is_valid(_per_parent(count=None))
    assert not presence_only.is_valid(_per_parent(count=None, min=1))
    assert not _accepted_by_build({"version": "5.0", "expectations": [_per_parent(count=None)]})
    assert _accepted_by_build({"version": "5.0", "expectations": [_per_parent(count=None, min=1)]})


def test_a_group_naming_no_field_is_refused_when_the_model_is_defined() -> None:
    with pytest.raises(TypeError, match=r"groups name no field: \['mni'\]"):

        class _Misspelled(_ExclusiveGroupsModel):
            exclusive_groups = (("count",), ("mni",))
            count: int | None = None


def test_only_an_exclusive_groups_model_publishes_groups() -> None:
    with pytest.raises(TypeError, match="exclusive field groups"):
        _publish_exclusive_groups({}, BaseModel)
