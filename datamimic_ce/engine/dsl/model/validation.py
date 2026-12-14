# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import re
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import Enum, auto

from pydantic import TypeAdapter, ValidationError

from datamimic_ce.engine.dsl.model.constraints import (
    COUNT_XOR_MAX,
    COUNT_XOR_MIN,
    EXIST_COUNT,
    KEY_DISTRIBUTION_VALUES,
    WEIGHTS_REQUIRE_VALUES,
    AllOrNone,
    AllowedValuesWhen,
    Constraint,
    Forbids,
    ForbidsWhenValue,
    MutuallyExclusive,
    MutuallyExclusiveWhen,
    RequiredOneOf,
    Requires,
    RequiresWhenValue,
    Unsupported,
    ValidValues,
    resolved_allowed,
    resolved_values,
)
from datamimic_ce.engine.dsl.targets import names_statement_operation
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    ATTR_COUNT,
    ATTR_DISTRIBUTION,
    ATTR_IN_DATE_FORMAT,
    ATTR_ITERATION_SELECTOR,
    ATTR_MAX_COUNT,
    ATTR_MIN_COUNT,
    ATTR_OUT_DATE_FORMAT,
    ATTR_SOURCE,
    ATTR_STORAGE,
    ATTR_TYPE,
    ATTR_UNIQUE,
)
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import DATA_TYPE_STRING
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat

# Parse XML bool attributes exactly like the pydantic bool fields do, so a "before"
# cross-field check can never disagree with the coerced value (e.g. unique="yes").
_BOOL_ADAPTER = TypeAdapter(bool)
_INT_ADAPTER = TypeAdapter(int)


def attribute_is_true(value: object) -> bool:
    """Use model boolean coercion for gates. Missing and invalid values do not open a gate."""
    if value is None:
        return False
    try:
        return _BOOL_ADAPTER.validate_python(value)
    except ValidationError:
        return False


def _constraint_gate_open(
    values: Mapping[str, object],
    attr: str,
    when_true: bool,
) -> bool:
    return attribute_is_true(values.get(attr)) if when_true else attr in values


class ConstraintKind(Enum):
    COUNT_BOUNDS = auto()
    COUNT_REQUIRED = auto()
    REQUIRED_ONE_OF = auto()
    MUTUALLY_EXCLUSIVE = auto()
    WEIGHTS = auto()
    UNIQUE = auto()
    MUTUALLY_EXCLUSIVE_WHEN = auto()
    REQUIRES = auto()
    ALL_OR_NONE = auto()
    FORBIDS = auto()
    UNSUPPORTED = auto()
    VALID_VALUES = auto()
    ALLOWED_WHEN = auto()
    VALUE_CONDITION = auto()


@dataclass(frozen=True, slots=True)
class ConstraintViolation:
    """Evidence from one failed declaration. Only schema names belong in the name lists."""

    kind: ConstraintKind
    message: str
    lint_only: bool
    attribute: str | None = None
    present: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    options: tuple[str, ...] = ()
    declared_message: str | None = None


@dataclass(frozen=True, slots=True)
class ValueDomain:
    values: frozenset[str]
    numeric_distribution: bool


def declared_values(constraints: tuple[Constraint, ...], attribute: str) -> ValueDomain | None:
    """Resolve the current vocabulary lazily, including an explicitly empty one."""
    for fact in constraints:
        if isinstance(fact, ValidValues) and fact.attr == attribute:
            return ValueDomain(resolved_values(fact), fact is KEY_DISTRIBUTION_VALUES)
    return None


def _mutually_exclusive_when_error(
    values: Mapping[str, object],
    fact: MutuallyExclusiveWhen,
) -> str | None:
    if not _constraint_gate_open(values, fact.when_attr, fact.when_true):
        return None
    present = [attr for attr in fact.attrs if attr in values]
    if len(present) <= 1:
        return None
    attrs_str = ", ".join(sorted(fact.attrs))
    return fact.message or (
        f"when '{fact.when_attr}' is present, at most one of [{attrs_str}] may be present, but got: {present}"
    )


def _requires_when_value_error(values: Mapping[str, object], fact: RequiresWhenValue) -> str | None:
    if values.get(fact.when_attr) not in fact.when_values:
        return None
    if any(attr in values for attr in fact.unless):
        return None
    if any(need in values for need in fact.needs):
        return None
    needs_str = ", ".join(sorted(fact.needs))
    values_str = ", ".join(sorted(fact.when_values))
    return fact.message or (
        f"when '{fact.when_attr}' is one of [{values_str}], at least one of [{needs_str}] must be present"
    )


def _forbidden_attributes(values: Mapping[str, object], fact: Forbids) -> list[str]:
    if fact.excludes_when_true:
        return [attr for attr in fact.excludes if attribute_is_true(values.get(attr))]
    return [attr for attr in fact.excludes if attr in values]


def _forbids_when_value_error(values: Mapping[str, object], fact: ForbidsWhenValue) -> str | None:
    if values.get(fact.when_attr) not in fact.when_values:
        return None
    present = [attr for attr in fact.excludes if attr in values]
    if not present:
        return None
    excludes_str = ", ".join(sorted(fact.excludes))
    values_str = ", ".join(sorted(fact.when_values))
    return fact.message or (
        f"when '{fact.when_attr}' is one of [{values_str}], none of [{excludes_str}] may be present, but got: {present}"
    )


def _value_violation(values: Mapping[str, object], fact: ValidValues | AllowedValuesWhen) -> ConstraintViolation | None:
    if fact.attr not in values:
        return None
    if isinstance(fact, AllowedValuesWhen):
        if not _constraint_gate_open(values, fact.when_attr, fact.when_true):
            return None
        if any(attr in values for attr in fact.unless):
            return None
        allowed = resolved_allowed(fact)
    else:
        allowed = resolved_values(fact)
    actual = values[fact.attr]
    if actual in allowed:
        return None
    options = tuple(sorted(str(value) for value in allowed))
    detail = f"'{fact.attr}' value must be one of [{', '.join(options)}], but got: '{actual}'"
    if isinstance(fact, AllowedValuesWhen):
        kind = ConstraintKind.UNIQUE if fact.when_attr == ATTR_UNIQUE else ConstraintKind.ALLOWED_WHEN
        message = (
            fact.message.replace("{actual_value}", str(actual))
            if fact.message is not None
            else f"when '{fact.when_attr}' is present, {detail}"
        )
    else:
        kind = ConstraintKind.VALID_VALUES
        message = fact.message or detail
    return ConstraintViolation(kind, message, fact.lint_only, fact.attr, options=options, declared_message=fact.message)


def _presence_violation(
    values: Mapping[str, object], fact: RequiredOneOf | MutuallyExclusive | AllOrNone
) -> ConstraintViolation | None:
    if isinstance(fact, RequiredOneOf):
        if any(attr in values for attr in fact.attrs):
            return None
        required = tuple(sorted(fact.attrs))
        error = fact.message or f"must define one of: {', '.join(required)}"
        kind = ConstraintKind.COUNT_REQUIRED if fact == EXIST_COUNT else ConstraintKind.REQUIRED_ONE_OF
        return ConstraintViolation(kind, error, fact.lint_only, required=required)
    if isinstance(fact, AllOrNone):
        found = fact.attrs.intersection(values)
        if not found or found == fact.attrs:
            return None
        error = fact.message or f"either all of [{', '.join(sorted(fact.attrs))}] must be present, or none"
        return ConstraintViolation(
            ConstraintKind.ALL_OR_NONE,
            error,
            fact.lint_only,
            present=tuple(sorted(found)),
            required=tuple(sorted(fact.attrs - found)),
            declared_message=fact.message,
        )
    present = [attr for attr in fact.attrs if attr in values]
    if len(present) <= 1:
        return None
    error = fact.message or f"at most one of [{', '.join(sorted(fact.attrs))}] may be present, but got: {present}"
    return ConstraintViolation(ConstraintKind.MUTUALLY_EXCLUSIVE, error, fact.lint_only, present=tuple(sorted(present)))


def _required_violation(values: Mapping[str, object], fact: Requires) -> ConstraintViolation | None:
    if not _constraint_gate_open(values, fact.attr, fact.when_true) or any(attr in values for attr in fact.needs):
        return None
    required = tuple(sorted(fact.needs))
    needs = ", ".join(required)
    error = fact.message or f"when '{fact.attr}' is present, at least one of [{needs}] must be present"
    kind = ConstraintKind.UNIQUE if fact.attr == ATTR_UNIQUE else ConstraintKind.REQUIRES
    if fact == WEIGHTS_REQUIRE_VALUES:
        kind = ConstraintKind.WEIGHTS
    return ConstraintViolation(kind, error, fact.lint_only, fact.attr, required=required, declared_message=fact.message)


def _forbidden_violation(values: Mapping[str, object], fact: Forbids) -> ConstraintViolation | None:
    if not _constraint_gate_open(values, fact.attr, fact.when_true):
        return None
    present = _forbidden_attributes(values, fact)
    if not present:
        return None
    excludes = ", ".join(sorted(fact.excludes))
    error = fact.message or (f"when '{fact.attr}' is present, none of [{excludes}] may be present, but got: {present}")
    kind = ConstraintKind.UNIQUE if fact.attr == ATTR_UNIQUE else ConstraintKind.FORBIDS
    return ConstraintViolation(
        kind, error, fact.lint_only, fact.attr, present=tuple(sorted(present)), declared_message=fact.message
    )


def _violation(values: Mapping[str, object], fact: Constraint) -> ConstraintViolation | None:
    if isinstance(fact, RequiredOneOf | MutuallyExclusive | AllOrNone):
        return _presence_violation(values, fact)
    if isinstance(fact, Requires):
        return _required_violation(values, fact)
    if isinstance(fact, Forbids):
        return _forbidden_violation(values, fact)
    if isinstance(fact, Unsupported):
        if fact.attr not in values:
            return None
        return ConstraintViolation(ConstraintKind.UNSUPPORTED, fact.message, fact.lint_only, fact.attr)
    if isinstance(fact, ValidValues | AllowedValuesWhen):
        return _value_violation(values, fact)
    if isinstance(fact, MutuallyExclusiveWhen):
        reason = _mutually_exclusive_when_error(values, fact)
        kind = ConstraintKind.MUTUALLY_EXCLUSIVE_WHEN
    elif isinstance(fact, RequiresWhenValue):
        reason = _requires_when_value_error(values, fact)
        kind = ConstraintKind.VALUE_CONDITION
    else:
        reason = _forbids_when_value_error(values, fact)
        kind = ConstraintKind.VALUE_CONDITION
    return None if reason is None else ConstraintViolation(kind, reason, fact.lint_only)


def _applicable_constraints(
    values: Mapping[str, object], constraints: tuple[Constraint, ...]
) -> tuple[Constraint, ...]:
    # A source-free clear or drop executes once with no generated rows.
    target = values.get("target")
    if isinstance(target, str) and EXIST_COUNT in constraints and names_statement_operation(target):
        return tuple(fact for fact in constraints if fact != EXIST_COUNT)
    return constraints


def check_element_constraints(values: Mapping[str, str], constraints: tuple[Constraint, ...]) -> None:
    """Validate a complete document element, including statement-operation semantics."""
    _check_declared(values, _applicable_constraints(values, constraints))


def inspect_constraints(
    tag: str, attributes: Mapping[str, str], constraints: tuple[Constraint, ...]
) -> tuple[ConstraintViolation, ...]:
    """Collect active semantic failures in declaration order, including advisory facts.

    Authoring inspects type and distribution separately using the declared domains.
    Count bounds form one check, including the numeric ordering of raw XML values.
    """
    failures: list[ConstraintViolation] = []
    checked_bounds = False
    for fact in _applicable_constraints(attributes, constraints):
        if isinstance(fact, ValidValues) and fact.attr in (ATTR_TYPE, ATTR_DISTRIBUTION):
            continue
        if isinstance(fact, MutuallyExclusive) and fact in (COUNT_XOR_MIN, COUNT_XOR_MAX):
            if not checked_bounds:
                checked_bounds = True
                try:
                    _check_count_bounds(attributes, tag)
                except ValueError as error:
                    failures.append(ConstraintViolation(ConstraintKind.COUNT_BOUNDS, str(error), False))
            continue
        failure = _violation(attributes, fact)
        if failure is not None:
            failures.append(failure)
    return tuple(failures)


def _check_declared(values: Mapping[str, object], constraints: tuple[Constraint, ...]) -> None:
    for fact in constraints:
        if fact.lint_only:
            continue
        failure = _violation(values, fact)
        if failure is not None:
            raise ValueError(failure.message)


def check_constraints(values: dict[str, object], constraints: tuple[Constraint, ...]) -> dict[str, object]:
    _check_declared(values, constraints)
    return values


def check_exist_count(values: dict[str, object]) -> dict[str, object]:
    return check_constraints(values, (EXIST_COUNT,))


def check_weights_require_values(values: dict[str, object]) -> dict[str, object]:
    return check_constraints(values, (WEIGHTS_REQUIRE_VALUES,))


def check_min_max_count(values: dict[str, object], element_tag: str) -> dict[str, object]:
    """Validate count versus minCount/maxCount, preserving raw XML semantics."""
    _check_count_bounds(values, element_tag)
    return values


def _check_count_bounds(values: Mapping[str, object], element_tag: str) -> None:
    key_set = values.keys()
    if ATTR_COUNT in key_set:
        if ATTR_MIN_COUNT in key_set or ATTR_MAX_COUNT in key_set:
            raise ValueError(
                f"'{ATTR_MIN_COUNT}' and '{ATTR_MAX_COUNT}' must not be defined "
                f"when '{ATTR_COUNT}' exists in <{element_tag}>"
            )
    elif ATTR_MIN_COUNT in key_set and ATTR_MAX_COUNT in key_set:
        try:
            min_count = _INT_ADAPTER.validate_python(values[ATTR_MIN_COUNT])
            max_count = _INT_ADAPTER.validate_python(values[ATTR_MAX_COUNT])
        except (TypeError, ValueError):
            return
        if min_count > max_count:
            raise ValueError(
                f"'{ATTR_MIN_COUNT}' value ({values[ATTR_MIN_COUNT]}) "
                f"must be less than or equal to '{ATTR_MAX_COUNT}' value ({values[ATTR_MAX_COUNT]})"
            )


def check_is_digit_or_script(value: str) -> str:
    if not value.isdigit() and re.match(r"^\{.+\}$", value) is None:
        raise ValueError(f"must be string of digits or script, but get: '{value}'")
    return value


class ModelUtil:
    @staticmethod
    def normalize_entity(value: str | None, attribute: str) -> str | None:
        """Entity names also serve as file basenames. Reject path syntax before use."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{attribute} must not be blank")
        if re.search(r"[/\\]|\.\.", stripped):
            raise ValueError(f"{attribute} must be a plain entity name, not a path: '{stripped}'")
        return stripped

    @staticmethod
    def normalize_export_uri(value: str | None) -> str | None:
        """Validate + normalize an exportUri into a safe local output-directory prefix.

        Mirrors DATAMIMIC EE's exportUri policy (prefix only, never a full path/URL): a string,
        no surrounding whitespace, not empty, no URL scheme, no backslash, no control chars - plus a
        traversal guard ('..'), since CE resolves it under the local output/ directory and it must not
        escape. Leading/trailing slashes are stripped. Returns None when unset.
        """
        if value is None:
            return None
        cleaned = value.strip()
        if value != cleaned or not cleaned:
            raise ValueError("exportUri must not be empty or padded with whitespace")
        if cleaned.partition("://")[1]:
            raise ValueError(f"exportUri must be a path prefix, not a URL: '{cleaned}'")
        if cleaned.partition("\\")[1]:
            raise ValueError(f"exportUri must use '/' separators, not backslashes: '{cleaned}'")
        if any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("exportUri must not contain control characters")
        if re.search(r"(?:^|/)\.\.(?:/|\Z)", cleaned):
            raise ValueError(f"exportUri must not traverse with '..': '{cleaned}'")
        return cleaned.strip("/")

    @staticmethod
    def check_valid_attributes(values: dict, valid_attributes: set[str]) -> dict:
        """
        Check if element's attributes are in valid attributes set
        :param values:
        :param valid_attributes:
        :return:
        """
        for key in values:
            if key not in valid_attributes:
                raise ValueError(f"invalid attribute '{key}', expect: {sorted(valid_attributes)}")
        return values

    @staticmethod
    def check_unique_constraints(
        values: dict,
        constraints: tuple["Constraint", ...] | None = None,
    ) -> dict:
        """'unique' draws distinct values without replacement from a finite pool — inline
        'values', a 'source', or a 'generator'. It implies distinct random order, so it only
        combines with distribution='random' (the default) and is incompatible with 'weights'
        (no weighted sampling without replacement), 'cyclic' and ordered/cumulated
        (no-repeat vs repeat/bell). Generator-backed unique uses task-level dedup in
        KeyVariableTask — the generator itself does not own uniqueness state.

        Delegate entirely to the model's declared unique constraints. Source-backed
        models default to the shared source-selection facts; <key> passes its numeric-
        distribution-specific fact tuple explicitly.
        """
        from datamimic_ce.engine.dsl.model.constraints import (
            UNIQUE_DISTRIBUTION_RANDOM,
            UNIQUE_FORBIDS_CYCLIC,
            UNIQUE_FORBIDS_WEIGHTS,
            UNIQUE_REQUIRES_POOL,
        )

        declared = (
            (
                UNIQUE_REQUIRES_POOL,
                UNIQUE_FORBIDS_WEIGHTS,
                UNIQUE_FORBIDS_CYCLIC,
                UNIQUE_DISTRIBUTION_RANDOM,
            )
            if constraints is None
            else constraints
        )
        return check_constraints(values, declared)

    @staticmethod
    def check_storage_constraints(values: dict) -> dict:
        """'storage' (value/data/iterator) exposes a materialized source POOL - it only makes
        sense on a source-backed <variable> (not entity=/constant=/values=/script=/pattern=/
        string=/generator=, none of which produce a pool). It's also incompatible with
        iterationSelector (per-row dynamic re-query, no stable pool to index into - matches the
        existing precedent that iterationSelector already ignores cyclic=/unique= too) and with a
        weighted-entity source (.wgt.ent.csv - a distribution-sampling source, not a pool to
        expose verbatim)."""
        if ATTR_STORAGE not in values:
            return values
        if ATTR_SOURCE not in values:
            raise ValueError(f"'{ATTR_STORAGE}' requires '{ATTR_SOURCE}' (it exposes a loaded source pool)")
        if values.get(ATTR_ITERATION_SELECTOR) is not None:
            raise ValueError(
                f"'{ATTR_STORAGE}' cannot be combined with '{ATTR_ITERATION_SELECTOR}' "
                "(no stable pool to index into - a fresh query runs per row)"
            )
        source = values.get(ATTR_SOURCE)
        if isinstance(source, str) and source.endswith(SourceFileFormat.WEIGHTED_ENTITY_CSV):
            raise ValueError(f"'{ATTR_STORAGE}' cannot be combined with a weighted-entity source ('{source}')")
        return values

    @staticmethod
    def check_valid_additional_source_attributes(values: dict) -> dict:
        """Check if additional attributes (cyclic, selector,...) are defined with 'source'.

        Delegate to declared constraints: SOURCE_COMPANIONS_WITH_CYCLIC.
        """
        from datamimic_ce.engine.dsl.model.constraints import SOURCE_COMPANIONS_WITH_CYCLIC

        return check_constraints(values, SOURCE_COMPANIONS_WITH_CYCLIC)

    @staticmethod
    def check_valid_additional_source_attributes_without_cyclic(values: dict) -> dict:
        """Check if additional attributes (selector, separator...) are defined with 'source',
        except cyclic can define without 'source'.

        Delegate to declared constraints: SOURCE_COMPANIONS_WITHOUT_CYCLIC.
        """
        from datamimic_ce.engine.dsl.model.constraints import SOURCE_COMPANIONS_WITHOUT_CYCLIC

        return check_constraints(values, SOURCE_COMPANIONS_WITHOUT_CYCLIC)

    @staticmethod
    def check_valid_additional_generator_entity_attributes(values: dict) -> dict:
        """Check if additional attributes (locale, dataset,...) are defined with 'generator' or 'entity'.

        Delegate to declared constraints: GENERATOR_ENTITY_ADDONS.
        """
        from datamimic_ce.engine.dsl.model.constraints import GENERATOR_ENTITY_ADDONS

        return check_constraints(values, GENERATOR_ENTITY_ADDONS)

    @staticmethod
    def check_not_empty(value) -> str:
        """
        Check if value is not None
        :param value:
        :return:
        """
        if value == "":
            raise ValueError("must be not empty")
        return value

    @staticmethod
    def check_is_digit(value) -> str:
        """
        Check if value is string of digits
        :param value:
        :return:
        """
        if not value.isdigit():
            raise ValueError(f"must be string of digits, but get: '{value}'")
        return value

    @staticmethod
    def check_valid_data_value(value: str, valid_values: AbstractSet[str]) -> str:
        """
        Check if data type is in valid set
        :param value:
        :param valid_values:
        :return:
        """
        if value not in valid_values:
            raise ValueError(f"must be one of following values {valid_values}, get unexpected value: '{value}'")
        return value

    @staticmethod
    def check_valid_pattern(value: str) -> str:
        """
        Check if attribute "pattern" is valid regex pattern
        :param value:
        :return:
        """
        if value is None:
            return value

        if not isinstance(value, str):
            raise ValueError(f"must be string, but got '{value}' with datatype {type(value).__name__}")
        if value == "" or value.isspace():
            raise ValueError("must be not empty string")
        try:
            re.compile(value)
        except re.error:
            raise ValueError(f"invalid regex pattern: '{value}'") from None

        return value

    @staticmethod
    def check_valid_in_out_date_format(values: dict) -> dict:
        """
        Check whether the attributes 'inDateFormat' and 'outDateFormat' are valid.
        :param values:
        :return:
        """
        key_set = set(values.keys())
        if ATTR_IN_DATE_FORMAT in key_set:
            in_date_value = values.get(ATTR_IN_DATE_FORMAT)
            # inDateFormat value must be string
            if not isinstance(in_date_value, str):
                raise ValueError(
                    f"'{ATTR_IN_DATE_FORMAT}' value type must be string, but got {type(in_date_value).__name__}"
                )
            if in_date_value == "" or in_date_value.isspace():
                raise ValueError(f"'{ATTR_IN_DATE_FORMAT}' value is empty")
        if ATTR_OUT_DATE_FORMAT in key_set:
            out_date_value = values.get(ATTR_OUT_DATE_FORMAT)
            # outDateFormat value must be string
            if not isinstance(out_date_value, str):
                raise ValueError(
                    f"'{ATTR_OUT_DATE_FORMAT}' value type must be string, but got {type(out_date_value).__name__}"
                )
            if out_date_value == "" or out_date_value.isspace():
                raise ValueError(f"'{ATTR_OUT_DATE_FORMAT}' value is empty")
            # generate output data type when outDateFormat is defined must be string
            if ATTR_TYPE in key_set and values.get(ATTR_TYPE) != DATA_TYPE_STRING:
                raise ValueError(
                    f"When '{ATTR_OUT_DATE_FORMAT}' is defined, '{ATTR_TYPE}' "
                    f"must be ignore (implicitly str) or must be '{DATA_TYPE_STRING}'"
                )
        return values

    @staticmethod
    def check_generation_mode_of_source(values: dict) -> dict:
        """Delegate the source-gated type/selector XOR to its central fact."""
        from datamimic_ce.engine.dsl.model.constraints import SOURCE_MODE_EXCLUSIVE

        return check_constraints(values, (SOURCE_MODE_EXCLUSIVE,))

    @staticmethod
    def check_valid_default_value(values: dict) -> dict:
        """Default value requires script to be defined.

        Delegate to declared constraint: DEFAULT_VALUE_REQUIRES_SCRIPT.
        """
        from datamimic_ce.engine.dsl.model.constraints import DEFAULT_VALUE_REQUIRES_SCRIPT

        return check_constraints(values, (DEFAULT_VALUE_REQUIRES_SCRIPT,))
