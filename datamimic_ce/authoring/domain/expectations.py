# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from __future__ import annotations

import json
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, ClassVar, Literal, get_args

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, JsonValue, field_validator, model_validator
from pydantic.json_schema import JsonDict

from .common import AuthoringModel, NonEmptyStrictStr, NonNegativeStrictInt
from .row_conditions import (
    MAX_DECIMAL_ADJUSTED_EXPONENT,
    MAX_STRING_LENGTH,
    ROW_CONDITION_GRAMMAR,
    parse_row_condition,
)

INTENT_REPAIR_ALIASES_SCHEMA_KEY = "x-datamimic-repair-aliases"


def _publish_alias_choices(schema: JsonDict, model: type[BaseModel]) -> None:
    """Publish every AliasChoices spelling of a field, which pydantic leaves out of the schema: the same value
    schema, never beside the field name, and one of the names required."""
    properties, required = schema["properties"], schema["required"]
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise TypeError("a model schema has properties and required")
    spelled: list[str] = []
    alternatives: list[JsonValue] = []
    excluded: JsonDict = {}
    for name in model.model_fields:
        alias = model.model_fields[name].validation_alias
        if not isinstance(alias, AliasChoices):
            continue
        spellings = [choice for choice in alias.choices if isinstance(choice, str) and choice != name]
        for spelling in spellings:
            properties[spelling] = properties[name]
            excluded[spelling] = {"not": {"required": [name]}}
        spelled.append(name)
        alternatives.append({"anyOf": [{"required": [choice]} for choice in (name, *spellings)]})
    schema["required"] = [name for name in required if name not in spelled]
    schema["dependentSchemas"] = excluded
    schema["allOf"] = alternatives


def _publish_exclusive_groups(schema: JsonDict, model: type[BaseModel]) -> None:
    """Publish that exactly one field group of the model is set. A group is set when one of its fields is present
    with a non-null value, so an explicit null counts as omitted, as it does in the model validator."""
    if not issubclass(model, _ExclusiveGroupsModel):
        raise TypeError("only a model with exclusive field groups publishes them")
    schema["oneOf"] = [
        {"anyOf": [{"required": [name], "properties": {name: {"not": {"type": "null"}}}} for name in group]}
        for group in model.exclusive_groups
    ]


class _ExclusiveGroupsModel(AuthoringModel):
    """A model of which exactly one field group may be set. The model validator and the published schema both read
    exclusive_groups, so a client validating against the schema and Build agree, also on explicit nulls."""

    model_config = ConfigDict(json_schema_extra=_publish_exclusive_groups)

    exclusive_groups: ClassVar[tuple[tuple[str, ...], ...]]

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: object) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        unknown = {name for group in cls.exclusive_groups for name in group} - set(cls.model_fields)
        if unknown:
            raise TypeError(f"{cls.__name__} groups name no field: {sorted(unknown)}")

    def set_groups(self) -> tuple[tuple[str, ...], ...]:
        """The groups holding at least one non-null field."""
        values = self.model_dump(include={name for group in self.exclusive_groups for name in group})
        return tuple(group for group in self.exclusive_groups if any(values[name] is not None for name in group))


class ExpectationIntentKind(StrEnum):
    EXACT_COUNT = "exact_count"
    PER_PARENT_COUNT = "per_parent_count"
    UNIQUE = "unique"
    FOREIGN_KEY = "foreign_key"
    ALLOWED_VALUES = "allowed_values"
    RANGE = "range"
    FIXED_VALUE = "fixed_value"
    FIELD_PRESENT = "field_present"
    FIELD_ABSENT = "field_absent"
    ROW_CONDITION = "row_condition"
    GROUP_SUM = "group_sum"
    GROUP_COUNT = "group_count"
    RUNNING_BALANCE = "running_balance"


class ExpectationSubjectKind(StrEnum):
    PRODUCT = "product"
    PER_PARENT = "per_parent"
    DECLARED_SINK = "declared_sink"


class DeclaredSinkIdentity(AuthoringModel):
    kind: Literal["database", "mongodb"]
    environment: NonEmptyStrictStr
    entity: NonEmptyStrictStr


class ProductRowsSubject(AuthoringModel):
    """All captured rows owned by one Authoring product."""

    kind: Literal[ExpectationSubjectKind.PRODUCT] = Field(
        default=ExpectationSubjectKind.PRODUCT, description="Expectation subject identity; must be 'product'."
    )
    product: NonEmptyStrictStr = Field(description="Product whose complete captured row set is evaluated.")
    list_field: NonEmptyStrictStr | None = None


class PerParentRowsSubject(AuthoringModel):
    """Captured child rows partitioned by their immediate parent product row."""

    kind: Literal[ExpectationSubjectKind.PER_PARENT] = Field(
        default=ExpectationSubjectKind.PER_PARENT, description="Expectation subject identity; must be 'per_parent'."
    )
    parent_product: NonEmptyStrictStr = Field(description="Immediate parent product defining each partition.")
    child_product: NonEmptyStrictStr = Field(description="Nested child product evaluated inside every partition.")


class DeclaredSinkRowsSubject(AuthoringModel):
    """Union of captured rows routed to one declared Authoring sink identity."""

    kind: Literal[ExpectationSubjectKind.DECLARED_SINK] = Field(
        default=ExpectationSubjectKind.DECLARED_SINK,
        description="Expectation subject identity; must be 'declared_sink'.",
    )
    sink: DeclaredSinkIdentity = Field(
        description="Declared database or MongoDB destination of inserted, updated or upserted rows; "
        "this does not prove external target state."
    )


ProductOrSinkSubject = Annotated[ProductRowsSubject | DeclaredSinkRowsSubject, Field(discriminator="kind")]
UniqueSubject = Annotated[
    ProductRowsSubject | PerParentRowsSubject | DeclaredSinkRowsSubject, Field(discriminator="kind")
]


class FieldSelection(AuthoringModel):
    """One field selected from a product or declared-sink row set."""

    subject: ProductOrSinkSubject = Field(description="Captured row set containing the selected field.")
    field: NonEmptyStrictStr = Field(description="Captured field selected from every contributing row.")


class ExactCountExpectation(AuthoringModel):
    """Require one product or declared sink to contain exactly the declared captured rows."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "exact_count",
        "subject": {"kind": "product", "product": "customers"},
        "count": 100,
    }

    kind: Literal[ExpectationIntentKind.EXACT_COUNT] = Field(
        default=ExpectationIntentKind.EXACT_COUNT, description="Expectation identity; must be 'exact_count'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink row set whose count is checked.")
    count: NonNegativeStrictInt = Field(
        description="Exact number of rows expected for the product.",
        json_schema_extra={INTENT_REPAIR_ALIASES_SCHEMA_KEY: ["exact_count"]},
    )


class PerParentCountExpectation(_ExclusiveGroupsModel):
    """Require each parent row to produce exactly the declared number of child rows, or a number inside an
    inclusive range (min and max)."""

    exclusive_groups: ClassVar[tuple[tuple[str, ...], ...]] = (("count",), ("min", "max"))

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "per_parent_count",
        "subject": {"kind": "per_parent", "parent_product": "orders", "child_product": "items"},
        "count": 3,
    }

    kind: Literal[ExpectationIntentKind.PER_PARENT_COUNT] = Field(
        default=ExpectationIntentKind.PER_PARENT_COUNT, description="Expectation identity; must be 'per_parent_count'."
    )
    subject: PerParentRowsSubject = Field(description="Nested child rows partitioned by immediate parent row.")
    count: NonNegativeStrictInt | None = Field(
        default=None, description="Exact child rows expected for each parent row. Omit or set null with min and max."
    )
    min: NonNegativeStrictInt | None = Field(
        default=None,
        description="Inclusive lower bound of child rows for each parent row, for example min 1 and max 5 for "
        "one to five orders per customer. Omit or set null with count.",
    )
    max: NonNegativeStrictInt | None = Field(
        default=None,
        description="Inclusive upper bound of child rows for each parent row. Omit or set null with count.",
    )

    @model_validator(mode="after")
    def exact_or_range(self) -> PerParentCountExpectation:
        chosen = self.set_groups()
        if len(chosen) > 1:
            raise ValueError("provide either count or min and max, not both")
        if not chosen:
            raise ValueError("provide count, or at least one of min and max")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError("min must not exceed max")
        return self


class UniqueExpectation(AuthoringModel):
    """Require captured field values to be unique within one explicit row-set subject."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "unique",
        "subject": {"kind": "product", "product": "orders"},
        "field": "external_order_id",
    }

    kind: Literal[ExpectationIntentKind.UNIQUE] = Field(
        default=ExpectationIntentKind.UNIQUE, description="Expectation identity; must be 'unique'."
    )
    subject: UniqueSubject = Field(description="Product, per-parent partition, or declared-sink union under test.")
    field: NonEmptyStrictStr = Field(
        description=(
            "Field whose captured values must be unique; declare external business keys explicitly "
            "rather than relying on singleton samples."
        )
    )

    scope: Literal["global", "per_parent"] = "global"


class ForeignKeyExpectation(AuthoringModel):
    """Require every captured child reference to exist in the parent product's key set."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "foreign_key",
        "child": {"subject": {"kind": "product", "product": "orders"}, "field": "customer_id"},
        "parent": {"subject": {"kind": "product", "product": "customers"}, "field": "id"},
    }

    kind: Literal[ExpectationIntentKind.FOREIGN_KEY] = Field(
        default=ExpectationIntentKind.FOREIGN_KEY, description="Expectation identity; must be 'foreign_key'."
    )
    child: FieldSelection = Field(description="Referencing field selected from product or declared-sink rows.")
    parent: FieldSelection = Field(description="Referenced field whose captured values form the valid key set.")


class AllowedValuesExpectation(AuthoringModel):
    """Require every captured field value to belong to one explicit accepted vocabulary."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "allowed_values",
        "subject": {"kind": "product", "product": "orders"},
        "field": "status",
        "values": ["new", "paid"],
    }

    kind: Literal[ExpectationIntentKind.ALLOWED_VALUES] = Field(
        default=ExpectationIntentKind.ALLOWED_VALUES, description="Expectation identity; must be 'allowed_values'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink row set containing the field.")
    field: NonEmptyStrictStr = Field(description="Field restricted to the declared value set.")
    values: tuple[JsonValue, ...] = Field(min_length=1, description="Complete set of accepted captured values.")


class RangeExpectation(AuthoringModel):
    """Require every captured numeric field value to remain inside inclusive bounds."""

    model_config = ConfigDict(json_schema_extra=_publish_alias_choices)

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "range",
        "subject": {"kind": "product", "product": "orders"},
        "field": "amount",
        "minimum": "0",
        "maximum": "10000",
    }

    kind: Literal[ExpectationIntentKind.RANGE] = Field(
        default=ExpectationIntentKind.RANGE, description="Expectation identity; must be 'range'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink row set containing the numeric field.")
    field: NonEmptyStrictStr = Field(description="Numeric field whose captured values are bounded.")
    # min and max are accepted because the <key> attributes of the same bounds are spelled so.
    minimum: Decimal = Field(
        validation_alias=AliasChoices("minimum", "min"),
        description="Inclusive accepted lower bound; min is the same field.",
    )
    maximum: Decimal = Field(
        validation_alias=AliasChoices("maximum", "max"),
        description="Inclusive accepted upper bound; max is the same field.",
    )

    @model_validator(mode="after")
    def ordered_bounds(self) -> RangeExpectation:
        if self.minimum > self.maximum:
            raise ValueError("minimum must not exceed maximum")
        return self


class FixedValueExpectation(AuthoringModel):
    """Require every captured field value to equal one JSON literal."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "fixed_value",
        "subject": {"kind": "product", "product": "orders"},
        "field": "currency",
        "value": "EUR",
    }

    kind: Literal[ExpectationIntentKind.FIXED_VALUE] = Field(
        default=ExpectationIntentKind.FIXED_VALUE, description="Expectation identity; must be 'fixed_value'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink row set containing the field.")
    field: NonEmptyStrictStr = Field(description="Field required to equal the declared value.")
    value: JsonValue = Field(description="Exact JSON value required in every captured row.")


class FieldPresentExpectation(AuthoringModel):
    """Require every captured row to contain one declared field."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "field_present",
        "subject": {"kind": "product", "product": "orders"},
        "field": "payment_id",
    }

    kind: Literal[ExpectationIntentKind.FIELD_PRESENT] = Field(
        default=ExpectationIntentKind.FIELD_PRESENT, description="Expectation identity; must be 'field_present'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink rows requiring the field.")
    field: NonEmptyStrictStr = Field(description="Field required in every captured row.")


class FieldAbsentExpectation(AuthoringModel):
    """Require every captured row to omit one forbidden field."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "field_absent",
        "subject": {"kind": "product", "product": "orders"},
        "field": "legacy_flag",
    }

    kind: Literal[ExpectationIntentKind.FIELD_ABSENT] = Field(
        default=ExpectationIntentKind.FIELD_ABSENT, description="Expectation identity; must be 'field_absent'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink rows that must omit the field.")
    field: NonEmptyStrictStr = Field(description="Field forbidden in every captured row.")


class RowConditionExpectation(AuthoringModel):
    """Require every captured product row to satisfy one boolean business expression."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "row_condition",
        "subject": {"kind": "product", "product": "orders"},
        "condition": "amount >= 0 and currency == 'EUR'",
    }

    kind: Literal[ExpectationIntentKind.ROW_CONDITION] = Field(
        default=ExpectationIntentKind.ROW_CONDITION, description="Expectation identity; must be 'row_condition'."
    )
    subject: ProductOrSinkSubject = Field(description="Product or declared-sink rows evaluated by the condition.")
    condition: NonEmptyStrictStr = Field(
        description=(
            "Closed Boolean expression over captured fields, comparisons, arithmetic and literal containers. "
            "Use field names and nested mapping access; len(value) is the only supported function. "
            "Arbitrary Python calls such as str() and isinstance() are not supported. " + ROW_CONDITION_GRAMMAR
        ),
        examples=["amount >= 0 and amount <= 100", "len(addresses) == 2"],
    )
    result_type: Literal["bool", "boolean"] = Field(
        default="bool", description='Result type of the row condition; "boolean" is the same as "bool".'
    )

    @field_validator("result_type")
    @classmethod
    def one_boolean_name(cls, value: str) -> Literal["bool"]:
        return "bool"

    @field_validator("condition")
    @classmethod
    def condition_uses_the_closed_row_grammar(cls, value: str) -> str:
        parse_row_condition(value)
        return value


class GroupSumReference(AuthoringModel):
    """The expected total or upper limit for each group, declared by a reference product."""

    subject: ProductRowsSubject = Field(
        description="Product listing all expected groups, one row per group. An empty reference fails the check."
    )
    key: NonEmptyStrictStr = Field(description="Unique string or integer group key in the reference product.")
    field: NonEmptyStrictStr = Field(description="Reference amount, under the same numeric rules as the summed field.")
    comparison: Literal["equal", "at_most"] = Field(
        default="equal",
        description="Require an equal total or an inclusive upper bound. A listed group without subject rows sums "
        "to zero; a subject group missing from the reference fails the check.",
    )


class GroupSumExpectation(_ExclusiveGroupsModel):
    """Check numeric sums per group against another sum or an amount declared by a reference product."""

    exclusive_groups: ClassVar[tuple[tuple[str, ...], ...]] = (("equals_field",), ("reference",))

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "group_sum",
        "subject": {"kind": "product", "product": "ledger_lines"},
        "group_by": "entry_id",
        "field": "debit_cents",
        "equals_field": "credit_cents",
    }

    kind: Literal[ExpectationIntentKind.GROUP_SUM] = Field(
        default=ExpectationIntentKind.GROUP_SUM, description="Expectation identity; must be 'group_sum'."
    )
    subject: ProductRowsSubject = Field(description="Complete captured product rows to sum.")
    group_by: NonEmptyStrictStr = Field(
        description="Field containing a string or integer group key in each row. Without a reference, no observed "
        "groups fails the check."
    )
    field: NonEmptyStrictStr = Field(
        description="Field to sum exactly. Finite numbers and decimal strings are accepted, including mixed numeric "
        "representations. Booleans, nulls, missing fields and non-numeric text fail the check. "
        f"Amounts have at most {MAX_STRING_LENGTH} coefficient digits, decimal strings are at most "
        f"{MAX_STRING_LENGTH} characters, and adjusted exponents must be within ±{MAX_DECIMAL_ADJUSTED_EXPONENT}."
    )
    equals_field: NonEmptyStrictStr | None = Field(
        default=None,
        description="Second numeric field summed under the same rules for equality. Omit or set null with reference.",
    )
    reference: GroupSumReference | None = Field(
        default=None,
        description="Expected amounts keyed by group in another product. Omit or set null with equals_field.",
    )

    @model_validator(mode="after")
    def one_comparison(self) -> GroupSumExpectation:
        if len(self.set_groups()) != 1:
            raise ValueError("provide exactly one of equals_field or reference")
        return self


class GroupCountExpectation(AuthoringModel):
    """Require every expected group to hold exactly its declared number of rows, and no other group to appear."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "group_count",
        "subject": {"kind": "product", "product": "timetable"},
        "group_by": "course_id",
        "reference": {"kind": "product", "product": "courses"},
        "reference_key": "course_id",
        "count_field": "sessions",
    }

    kind: Literal[ExpectationIntentKind.GROUP_COUNT] = Field(
        default=ExpectationIntentKind.GROUP_COUNT, description="Expectation identity; must be 'group_count'."
    )
    subject: ProductRowsSubject = Field(description="Complete captured product rows that are counted by group.")
    group_by: NonEmptyStrictStr = Field(
        description="Field of the subject rows holding a string or integer group key; a row without a usable key "
        "fails the check."
    )
    reference: ProductRowsSubject = Field(
        description="Complete captured product that lists every expected group in one row each. A group of the "
        "reference without a subject row counts 0 rows; a group of the subject that the reference does not list "
        "fails the check. A reference without rows fails the check."
    )
    reference_key: NonEmptyStrictStr = Field(
        description="Field of the reference rows holding the group key, a string or an integer, unique per row."
    )
    count_field: NonEmptyStrictStr = Field(
        description="Field of the reference rows holding the exact number of subject rows expected for the group: "
        "a whole number from 0. Booleans, nulls, text, fractions and negative numbers fail the check."
    )


class RunningBalanceExpectation(AuthoringModel):
    """Require the signed balance after each posting to meet an inclusive minimum."""

    usage_example: ClassVar[dict[str, JsonValue]] = {
        "kind": "running_balance",
        "subject": {"kind": "product", "product": "ledger_lines"},
        "field": "signed_cents",
        "order_by": ["posted_on", "posting_rank", "line_id"],
        "group_by": "account_id",
        "minimum": "0",
    }

    kind: Literal[ExpectationIntentKind.RUNNING_BALANCE] = Field(
        default=ExpectationIntentKind.RUNNING_BALANCE,
        description="Expectation identity; must be 'running_balance'.",
    )
    subject: ProductRowsSubject = Field(description="Complete captured product rows. An empty product fails.")
    field: NonEmptyStrictStr = Field(
        description="Signed amount added exactly at each posting. Finite numbers and decimal strings are accepted; "
        "missing amounts, nulls and booleans fail. Amounts use the same numeric bounds as group_sum."
    )
    order_by: tuple[NonEmptyStrictStr, ...] = Field(
        min_length=1,
        json_schema_extra={"uniqueItems": True},
        description="Ascending order fields, from first sort key to final tie-breaker. Each field must contain only "
        "one comparable family: finite numbers, strings, dates or naive datetimes. Missing values, nulls, booleans "
        "and ties on all order fields within a group fail.",
    )
    group_by: NonEmptyStrictStr | None = Field(
        default=None,
        description="Optional string or integer group key. Each group starts at zero; omit to use a single balance.",
    )
    minimum: Decimal = Field(
        description="Inclusive minimum after each posting, not applied to the starting zero. "
        f"At most {MAX_STRING_LENGTH} coefficient digits and adjusted exponent within ±{MAX_DECIMAL_ADJUSTED_EXPONENT}."
    )

    @field_validator("order_by")
    @classmethod
    def distinct_order_fields(cls, fields: tuple[str, ...]) -> tuple[str, ...]:
        if len(set(fields)) != len(fields):
            raise ValueError("order_by must list distinct fields")
        return fields

    @field_validator("minimum")
    @classmethod
    def bounded_minimum(cls, minimum: Decimal) -> Decimal:
        if (
            abs(Decimal.adjusted(minimum)) > MAX_DECIMAL_ADJUSTED_EXPONENT
            or len(Decimal.as_tuple(minimum).digits) > MAX_STRING_LENGTH
        ):
            raise ValueError("minimum exceeds the numeric bounds")
        return minimum


ExpectationIntent = Annotated[
    ExactCountExpectation
    | PerParentCountExpectation
    | UniqueExpectation
    | ForeignKeyExpectation
    | AllowedValuesExpectation
    | RangeExpectation
    | FixedValueExpectation
    | FieldPresentExpectation
    | FieldAbsentExpectation
    | RowConditionExpectation
    | GroupSumExpectation
    | GroupCountExpectation
    | RunningBalanceExpectation,
    Field(discriminator="kind"),
]
ExpectationSubject = ProductRowsSubject | PerParentRowsSubject | DeclaredSinkRowsSubject
_MODELS = {model.model_fields["kind"].default: model for model in get_args(get_args(ExpectationIntent)[0])}


def expectation_example(kind: ExpectationIntentKind) -> dict[str, JsonValue]:
    return _MODELS[kind].usage_example


# The keys that agents write for the products of a per-parent count.
_SIDES = (("child",), ("parent",))
_MISPLACED_PRODUCT_KEYS = (("product",), ("kind",), ("subject",))
_PER_PARENT_KEYS = (("subject",), ("parent",), ("child",), ("parent_field",), ("child_field",))


def expectation_repair(location: tuple[str | int, ...]) -> str | None:
    """The shape of the expectation kind a validation location names, and the field to rename when the location
    is a known wrong name; None outside an expectation. Locations hold field names only, never values."""
    kinds = {kind.value: kind for kind in ExpectationIntentKind}
    for index in range(1, len(location)):
        before, part = location[index - 1], location[index]
        # The kind is the union tag right after an item of "expectations" or after an "expectation" field.
        tagged = location[index - 1 : index] == ("expectation",) or (
            isinstance(before, int) and location[index - 2 : index - 1] == ("expectations",)
        )
        if not tagged or not isinstance(part, str) or part not in kinds:
            continue
        kind = kinds[part]
        model = _MODELS[kind]
        rename = ""
        rest = location[index + 1 :]
        # Only a misplaced product names the side shape; a field typo beside a right subject gets the plain shape.
        misplaced = rest[:1] in _SIDES and rest[1:2] in _MISPLACED_PRODUCT_KEYS
        if kind is ExpectationIntentKind.FOREIGN_KEY and misplaced:
            side = rest[0]
            rename = (
                f"Put the product of {side} inside subject: "
                f'"{side}": {{"subject": {{"kind": "product", "product": "<product>"}}, "field": "<field>"}}. '
            )
        elif kind is ExpectationIntentKind.PER_PARENT_COUNT and rest[:1] in _PER_PARENT_KEYS:
            rename = (
                'Put both products inside subject: "subject": {"kind": "per_parent", "parent_product": "<parent>", '
                '"child_product": "<child>"}; the child must be a nested <generate> inside the parent, and its rows '
                "are grouped by that nesting, so no field names the grouping. "
            )
        elif kind is ExpectationIntentKind.ROW_CONDITION and rest == ("result_type",):
            rename = "Omit result_type: a row condition is always boolean. "
        elif rest:
            wrong = rest[0]
            for name in model.model_fields:
                field = model.model_fields[name]
                extra = field.json_schema_extra
                aliases = (
                    extra[INTENT_REPAIR_ALIASES_SCHEMA_KEY]
                    if isinstance(extra, dict) and INTENT_REPAIR_ALIASES_SCHEMA_KEY in extra
                    else None
                )
                alias = field.validation_alias
                if isinstance(alias, AliasChoices) and wrong != name and wrong in alias.choices:
                    # An accepted spelling is extra only beside the field name.
                    rename = f"Write only one of {wrong} and {name}. "
                elif isinstance(aliases, list) and wrong in aliases:
                    rename = f"Rename {wrong} to {name}. "
        shape = json.dumps(model.usage_example)
        return f"{rename}A {kind.value} expectation has this shape: {shape}"
    return None


def expectation_subjects(expectation: ExpectationIntent) -> tuple[ExpectationSubject, ...]:
    """Return every row-set subject addressed by an expectation."""
    if isinstance(expectation, ForeignKeyExpectation):
        return (expectation.child.subject, expectation.parent.subject)
    if isinstance(expectation, GroupCountExpectation):
        return (expectation.subject, expectation.reference)
    if isinstance(expectation, GroupSumExpectation) and expectation.reference is not None:
        return (expectation.subject, expectation.reference.subject)
    return (expectation.subject,)


def expectation_field(expectation: ExpectationIntent) -> str | None:
    """The field that an expectation checks; a foreign key names its referencing (child) field."""
    if isinstance(expectation, ForeignKeyExpectation):
        return expectation.child.field
    if isinstance(expectation, ExactCountExpectation | PerParentCountExpectation | RowConditionExpectation):
        return None
    if isinstance(expectation, GroupCountExpectation):
        return expectation.group_by
    return expectation.field


def expectation_identity(expectation: ExpectationIntent) -> tuple[object, ...]:
    """Return the complete semantic identity for an acceptance expectation."""
    if isinstance(expectation, ExactCountExpectation):
        return (expectation.kind, _subject_identity(expectation.subject), expectation.count)
    if isinstance(expectation, PerParentCountExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.count,
            expectation.min,
            expectation.max,
        )
    if isinstance(expectation, UniqueExpectation):
        return (expectation.kind, _subject_identity(expectation.subject), expectation.field, expectation.scope)
    if isinstance(expectation, ForeignKeyExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.child.subject),
            expectation.child.field,
            _subject_identity(expectation.parent.subject),
            expectation.parent.field,
        )
    if isinstance(expectation, AllowedValuesExpectation):
        values = tuple(
            sorted(
                {
                    json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
                    for value in expectation.values
                }
            )
        )
        return (expectation.kind, _subject_identity(expectation.subject), expectation.field, values)
    if isinstance(expectation, RangeExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.field,
            expectation.minimum,
            expectation.maximum,
        )
    if isinstance(expectation, FixedValueExpectation):
        value = json.dumps(expectation.value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        return (expectation.kind, _subject_identity(expectation.subject), expectation.field, value)
    if isinstance(expectation, FieldPresentExpectation | FieldAbsentExpectation):
        return (expectation.kind, _subject_identity(expectation.subject), expectation.field)
    if isinstance(expectation, GroupSumExpectation):
        reference = expectation.reference
        if reference is not None:
            return (
                expectation.kind,
                _subject_identity(expectation.subject),
                expectation.group_by,
                expectation.field,
                _subject_identity(reference.subject),
                reference.key,
                reference.field,
                reference.comparison,
            )
        assert expectation.equals_field is not None
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.group_by,
            *sorted((expectation.field, expectation.equals_field)),
        )
    if isinstance(expectation, GroupCountExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.group_by,
            _subject_identity(expectation.reference),
            expectation.reference_key,
            expectation.count_field,
        )
    if isinstance(expectation, RunningBalanceExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.field,
            expectation.order_by,
            expectation.group_by,
            expectation.minimum,
        )
    if isinstance(expectation, RowConditionExpectation):
        return (
            expectation.kind,
            _subject_identity(expectation.subject),
            expectation.condition,
            expectation.result_type,
        )
    raise TypeError(f"unsupported expectation kind {expectation.kind!r}")


def _subject_identity(subject: AuthoringModel) -> str:
    return json.dumps(subject.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
