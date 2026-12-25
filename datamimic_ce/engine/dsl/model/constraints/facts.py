# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Declarative constraint vocabulary and central CE element-rule registry.

This module is the SPOT for business rules that can be expressed from XML
attributes. Models execute these facts, while authoring schema/reference/lint
derive from the same tuples. Each constraint is a frozen dataclass capturing:

- The attributes involved
- Optional truthiness gates (when_true: some rules apply only when an attr is truthy)
- Optional lint-only flags (facts the engine doesn't hard-enforce)
- Optional message overrides (exact error strings from the validators being migrated)

The JSON schema exposure is derived by a shared callable factory
(``constraints_schema_extra``) bound explicitly to each model's central tuple.
This ensures one declaration, all consumers derive consistently.
"""

# Attribute constants (imported at module level to avoid circular imports)
from datamimic_ce.engine.dsl.model.constraints.types import (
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
)
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import (
    ATTR_COLUMNS,
    ATTR_CONDITION,
    ATTR_CONSTANT,
    ATTR_COUNT,
    ATTR_CYCLIC,
    ATTR_DEFAULT_VALUE,
    ATTR_DISTRIBUTION,
    ATTR_END,
    ATTR_ENTITY,
    ATTR_GENERATOR,
    ATTR_GRANULARITY,
    ATTR_INTERVAL,
    ATTR_MAX,
    ATTR_MAX_COUNT,
    ATTR_MAX_LENGTH,
    ATTR_MIME_TYPE,
    ATTR_MIN,
    ATTR_MIN_COUNT,
    ATTR_MIN_LENGTH,
    ATTR_MP_PLATFORM,
    ATTR_NULL_QUOTA,
    ATTR_OFFSET,
    ATTR_OUT_DATE_FORMAT,
    ATTR_PATTERN,
    ATTR_SCRIPT,
    ATTR_SELECTOR,
    ATTR_SEPARATOR,
    ATTR_SOURCE,
    ATTR_SOURCE_ENTITY,
    ATTR_SOURCE_SCRIPTED,
    ATTR_START,
    ATTR_STORAGE,
    ATTR_STRING,
    ATTR_TYPE,
    ATTR_UNIQUE,
    ATTR_URI,
    ATTR_VALUES,
    ATTR_WEIGHT_COLUMN,
    ATTR_WEIGHTS,
    ATTR_WHERE,
)
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import (
    DATA_TYPE_BINARY,
    DATA_TYPE_BOOL,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_LIST,
    DATA_TYPE_LITERAL,
    DATA_TYPE_STRING,
)

# ============================================================================
# Module-level constraint constants used by multiple models and delegating
# ModelUtil methods (shared vocabulary, drift-proof by single source)
# ============================================================================

# Fact 2: weights requires values (check_weights_require_values in model_util:109-113)
WEIGHTS_REQUIRE_VALUES = Requires(
    ATTR_WEIGHTS,
    frozenset((ATTR_VALUES,)),
    message="'weights' is only allowed together with 'values'",
)

# Fact 1: at least one count-like attribute must exist (check_exist_count in model_util:95-106)
EXIST_COUNT = RequiredOneOf(
    frozenset(
        (ATTR_SOURCE, ATTR_SCRIPT, ATTR_COUNT, ATTR_MIN_COUNT, ATTR_MAX_COUNT, ATTR_START, ATTR_END, ATTR_INTERVAL)
    ),
    message="Missing attribute 'count' ('count' might be optional in case 'source and script are not defined')",
)

# Fact 3a: unique requires values or source (check_unique_constraints, part 1)
UNIQUE_REQUIRES_POOL = Requires(
    ATTR_UNIQUE,
    frozenset((ATTR_VALUES, ATTR_SOURCE, ATTR_GENERATOR)),
    when_true=True,
    message="'unique' requires 'values', 'source' or 'generator' (a finite pool)",
)

# <key source="...wgt.csv"> is a legacy weighted-source mode with replacement;
# source-backed unique belongs to <variable>/<generate>/<nestedKey>/<reference>.
# <key generator="..."> with unique="true" uses task-level dedup (retry loop in
# KeyVariableTask), not generator-owned uniqueness state.
KEY_UNIQUE_REQUIRES_VALUES = Requires(
    ATTR_UNIQUE,
    frozenset((ATTR_VALUES, ATTR_GENERATOR)),
    when_true=True,
    message="'unique' on <key> requires 'values' or 'generator'; key source= is weighted with replacement",
)

# Fact 3b: unique forbids weights (check_unique_constraints, part 2)
UNIQUE_FORBIDS_WEIGHTS = Forbids(
    ATTR_UNIQUE,
    frozenset((ATTR_WEIGHTS,)),
    when_true=True,
    message="'unique' cannot be combined with 'weights'",
)

# Fact 3c: unique forbids cyclic (both truthy) (check_unique_constraints, part 3)
UNIQUE_FORBIDS_CYCLIC = Forbids(
    ATTR_UNIQUE,
    frozenset((ATTR_CYCLIC,)),
    when_true=True,
    excludes_when_true=True,
    message="'unique' cannot be combined with 'cyclic' (no-repeat vs repeat)",
)

# Fact 3d: source-backed unique pins source selection to 'random'. The generic
# executor renders ``actual_value`` from this same fact, so runtime, lint and
# authoring all consume one declaration.
UNIQUE_DISTRIBUTION_RANDOM = AllowedValuesWhen(
    ATTR_DISTRIBUTION,
    frozenset(("random",)),  # SourceDistribution.RANDOM.value
    ATTR_UNIQUE,
    when_true=True,
    message="'unique' only combines with distribution='random' (it implies distinct random order), "
    "not '{actual_value}'",  # noqa: F541  # runtime .format() placeholder, not an f-string
)

# A <key> uses distribution= for NumberDistribution over a numeric range, not
# SourceDistribution for source-row selection. Combining that independent
# numeric shape with unique pool selection is therefore always invalid.
KEY_UNIQUE_FORBIDS_DISTRIBUTION = Forbids(
    ATTR_UNIQUE,
    frozenset((ATTR_DISTRIBUTION,)),
    when_true=True,
    message="'unique' cannot be combined with 'distribution' on <key> "
    "(key distribution shapes a numeric range, not source selection)",
)

# Fact 3e: count XOR minCount (check_min_max_count, part 1 — minCount>maxCount ordering stays imperative)
COUNT_XOR_MIN = MutuallyExclusive(
    frozenset((ATTR_COUNT, ATTR_MIN_COUNT)),
    # Message is parameterized by element_tag in delegate; declared here for schema only
    message=None,
)

# Fact 3f: count XOR maxCount (check_min_max_count, part 2)
COUNT_XOR_MAX = MutuallyExclusive(
    frozenset((ATTR_COUNT, ATTR_MAX_COUNT)),
    # Message is parameterized by element_tag in delegate; declared here for schema only
    message=None,
)

# Fact 5a-e: companion attributes require source (check_valid_additional_source_attributes)
# Ordered to match original list at model_util.py:207-213 for consistent error ordering.
# Messages reproduce the original _check_valid_additional_attributes f-string output exactly,
# including its quoted-tuple rendering of main_attributes: '('source',)'.
CYCLIC_REQUIRES_SOURCE = Requires(
    ATTR_CYCLIC,
    frozenset((ATTR_SOURCE,)),
    message="'cyclic' is only allowed when one of '('source',)' is defined",
)
SELECTOR_REQUIRES_SOURCE = Requires(
    ATTR_SELECTOR,
    frozenset((ATTR_SOURCE,)),
    message="'selector' is only allowed when one of '('source',)' is defined",
)
SEPARATOR_REQUIRES_SOURCE = Requires(
    ATTR_SEPARATOR,
    frozenset((ATTR_SOURCE,)),
    message="'separator' is only allowed when one of '('source',)' is defined",
)
SOURCE_SCRIPTED_REQUIRES_SOURCE = Requires(
    ATTR_SOURCE_SCRIPTED,
    frozenset((ATTR_SOURCE,)),
    message="'sourceScripted' is only allowed when one of '('source',)' is defined",
)
WEIGHT_COLUMN_REQUIRES_SOURCE = Requires(
    ATTR_WEIGHT_COLUMN,
    frozenset((ATTR_SOURCE,)),
    message="'weightColumn' is only allowed when one of '('source',)' is defined",
)
SOURCE_ENTITY_REQUIRES_SOURCE = Requires(
    ATTR_SOURCE_ENTITY,
    frozenset((ATTR_SOURCE,)),
    message="'sourceEntity' requires 'source'",
)

# Tuple of all source companions (used by both check_valid_additional_source_attributes
# and check_valid_additional_source_attributes_without_cyclic)
SOURCE_COMPANIONS_WITH_CYCLIC: tuple[Requires, ...] = (
    CYCLIC_REQUIRES_SOURCE,
    SELECTOR_REQUIRES_SOURCE,
    SEPARATOR_REQUIRES_SOURCE,
    SOURCE_SCRIPTED_REQUIRES_SOURCE,
    WEIGHT_COLUMN_REQUIRES_SOURCE,
)

SOURCE_COMPANIONS_WITHOUT_CYCLIC: tuple[Requires, ...] = (
    SELECTOR_REQUIRES_SOURCE,
    SEPARATOR_REQUIRES_SOURCE,
    SOURCE_SCRIPTED_REQUIRES_SOURCE,
    WEIGHT_COLUMN_REQUIRES_SOURCE,
)

# Element-specific projections. A rule exposed for a tag must never mention an
# attribute that tag cannot accept; otherwise CLI/MCP would recommend invalid XML.
GENERATE_SOURCE_COMPANIONS: tuple[Requires, ...] = (
    CYCLIC_REQUIRES_SOURCE,
    SELECTOR_REQUIRES_SOURCE,
    SEPARATOR_REQUIRES_SOURCE,
    SOURCE_SCRIPTED_REQUIRES_SOURCE,
    SOURCE_ENTITY_REQUIRES_SOURCE,
)
KEY_SOURCE_COMPANIONS: tuple[Requires, ...] = (
    SELECTOR_REQUIRES_SOURCE,
    SEPARATOR_REQUIRES_SOURCE,
)
VARIABLE_SOURCE_COMPANIONS: tuple[Requires, ...] = (
    CYCLIC_REQUIRES_SOURCE,
    SELECTOR_REQUIRES_SOURCE,
    SEPARATOR_REQUIRES_SOURCE,
    SOURCE_SCRIPTED_REQUIRES_SOURCE,
    WEIGHT_COLUMN_REQUIRES_SOURCE,
    SOURCE_ENTITY_REQUIRES_SOURCE,
)
NESTED_KEY_SOURCE_COMPANIONS: tuple[Requires, ...] = (
    SEPARATOR_REQUIRES_SOURCE,
    SOURCE_SCRIPTED_REQUIRES_SOURCE,
    SOURCE_ENTITY_REQUIRES_SOURCE,
)

# Fact 6: addon attributes require generator OR entity (check_valid_additional_generator_entity_attributes)
# Messages reproduce the original _check_valid_additional_attributes f-string output exactly.
DATASET_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "dataset",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'dataset' is only allowed when one of '('generator', 'entity')' is defined",
)
LOCALE_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "locale",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'locale' is only allowed when one of '('generator', 'entity')' is defined",
)
AGE_MIN_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "ageMin",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'ageMin' is only allowed when one of '('generator', 'entity')' is defined",
)
AGE_MAX_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "ageMax",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'ageMax' is only allowed when one of '('generator', 'entity')' is defined",
)
CONDITIONS_INCLUDE_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "conditionsInclude",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'conditionsInclude' is only allowed when one of '('generator', 'entity')' is defined",
)
CONDITIONS_EXCLUDE_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "conditionsExclude",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'conditionsExclude' is only allowed when one of '('generator', 'entity')' is defined",
)
RNG_SEED_REQUIRES_GENERATOR_OR_ENTITY = Requires(
    "rngSeed",
    frozenset((ATTR_GENERATOR, ATTR_ENTITY)),
    message="'rngSeed' is only allowed when one of '('generator', 'entity')' is defined",
)

GENERATOR_ENTITY_ADDONS: tuple[Requires, ...] = (
    DATASET_REQUIRES_GENERATOR_OR_ENTITY,
    LOCALE_REQUIRES_GENERATOR_OR_ENTITY,
    AGE_MIN_REQUIRES_GENERATOR_OR_ENTITY,
    AGE_MAX_REQUIRES_GENERATOR_OR_ENTITY,
    CONDITIONS_INCLUDE_REQUIRES_GENERATOR_OR_ENTITY,
    CONDITIONS_EXCLUDE_REQUIRES_GENERATOR_OR_ENTITY,
    RNG_SEED_REQUIRES_GENERATOR_OR_ENTITY,
)

# Fact 7: default value requires script (check_valid_default_value)
DEFAULT_VALUE_REQUIRES_SCRIPT = Requires(
    ATTR_DEFAULT_VALUE,
    frozenset((ATTR_SCRIPT,)),
    message="Attribute 'defaultValue' must be defined along with 'script'",
)

# ---------------------------------------------------------------------------
# Element-specific rule facts.  Keep the instances here, never in model files:
# this module is the rule SPOT; models only select/execute these declarations.

SOURCE_MODE_EXCLUSIVE = MutuallyExclusiveWhen(
    ATTR_SOURCE,
    frozenset((ATTR_TYPE, ATTR_SELECTOR)),
    message="Only one of 'type' or 'selector' can be defined together with 'source'",
)

TIMESERIES_ALL_OR_NONE = AllOrNone(frozenset((ATTR_START, ATTR_END, ATTR_INTERVAL)))
GENERATE_OFFSET_REQUIRES_SOURCE = Requires(
    ATTR_OFFSET,
    frozenset((ATTR_SOURCE,)),
    message="'offset' requires a 'source' - it skips the first N source rows",
)
# where= selects rows of a file or memstore source; columns= selects output columns of a file source (#447, #1085).
GENERATE_ROW_SELECTION_CONSTRAINTS: tuple[Constraint, ...] = (
    Requires(ATTR_WHERE, frozenset((ATTR_SOURCE,)), message="'where' requires a 'source' - it keeps source rows"),
    Requires(
        ATTR_COLUMNS, frozenset((ATTR_SOURCE,)), message="'columns' requires a 'source' - it selects source columns"
    ),
    Forbids(
        ATTR_WHERE,
        frozenset((ATTR_OFFSET,)),
        message="'where' cannot be combined with 'offset': remove offset= and express the skip in where=",
    ),
)
ITERATE_REQUIRES_SOURCE = RequiredOneOf(
    frozenset((ATTR_SOURCE,)),
    message="<iterate> requires a 'source' to iterate over; use <generate> for synthetic data",
)

KEY_GENERATION_REQUIRED = RequiredOneOf(
    frozenset(
        (
            ATTR_TYPE,
            ATTR_SOURCE,
            ATTR_VALUES,
            ATTR_SCRIPT,
            ATTR_GENERATOR,
            ATTR_CONSTANT,
            ATTR_PATTERN,
            ATTR_STRING,
        )
    )
)
KEY_GENERATION_EXCLUSIVE = MutuallyExclusive(
    frozenset((ATTR_SOURCE, ATTR_VALUES, ATTR_SCRIPT, ATTR_GENERATOR, ATTR_CONSTANT, ATTR_PATTERN))
)
KEY_TYPE_VALUES = ValidValues(
    ATTR_TYPE,
    frozenset(
        (
            DATA_TYPE_STRING,
            DATA_TYPE_INT,
            DATA_TYPE_FLOAT,
            DATA_TYPE_DECIMAL,
            DATA_TYPE_BOOL,
            DATA_TYPE_BINARY,
        )
    ),
)
KEY_UNIQUE_CONSTRAINTS: tuple[Constraint, ...] = (
    KEY_UNIQUE_REQUIRES_VALUES,
    UNIQUE_FORBIDS_WEIGHTS,
    KEY_UNIQUE_FORBIDS_DISTRIBUTION,
)
KEY_DISTRIBUTION_REQUIRES_TYPE = Requires(
    ATTR_DISTRIBUTION,
    frozenset((ATTR_TYPE,)),
    message="'distribution' on a <key> requires a numeric type",
)
KEY_DISTRIBUTION_REQUIRES_RANGE = Requires(
    ATTR_DISTRIBUTION,
    frozenset((ATTR_MIN, ATTR_MAX)),
    message="'distribution' on a <key> needs a range - add min= and/or max=",
)
# Range attributes shape a numeric type= draw (KeyStatement.range_generator) or are the arguments of
# generator= (key_variable_task._generator_call); every other value source would silently ignore them.
_KEY_RANGE_ATTRS = (ATTR_MIN, ATTR_MAX, ATTR_GRANULARITY)
_KEY_RANGE_SOURCES = frozenset((ATTR_TYPE, ATTR_GENERATOR))
_KEY_RANGE_MESSAGE = (
    "'min', 'max' and 'granularity' on a <key> apply to type= or generator= only: write "
    'type="int" min="1" max="9", or generator="IntegerGenerator" min="1" max="9"'
)
# Length attributes shape a type="string"/"binary" draw or are the min_len/max_len arguments of generator= (#459).
_KEY_LENGTH_ATTRS = (ATTR_MIN_LENGTH, ATTR_MAX_LENGTH)
_KEY_LENGTH_MESSAGE = (
    "'minLength' and 'maxLength' on a <key> apply to type= or generator= only: write "
    'type="string" minLength="1" maxLength="9", or generator="StringGenerator" minLength="1" maxLength="9"'
)
_KEY_DISTRIBUTION_GENERATOR_MESSAGE = (
    "'distribution' on a <key> shapes a type= range; with generator= write it in the call: "
    'generator="IntegerGenerator(min=1, max=9, distribution=NumberDistribution.CUMULATED)"'
)
KEY_RANGE_CONSTRAINTS: tuple[Constraint, ...] = (
    *(Requires(attr, _KEY_RANGE_SOURCES, message=_KEY_RANGE_MESSAGE) for attr in _KEY_RANGE_ATTRS),
    *(
        Forbids(attr, KEY_GENERATION_REQUIRED.attrs - _KEY_RANGE_SOURCES, message=_KEY_RANGE_MESSAGE)
        for attr in _KEY_RANGE_ATTRS
    ),
    # The numeric type gates shape the type= draw only; next to generator= the type casts the drawn value (#458).
    *(
        AllowedValuesWhen(
            ATTR_TYPE,
            frozenset((DATA_TYPE_INT, DATA_TYPE_FLOAT, DATA_TYPE_DECIMAL)),
            attr,
            unless=frozenset((ATTR_GENERATOR,)),
            message=f"'{attr}' on a <key> without generator= requires type='int', 'float', or 'decimal', "
            "not '{actual_value}'",
        )
        for attr in (ATTR_MIN, ATTR_MAX)
    ),
    AllowedValuesWhen(
        ATTR_TYPE,
        frozenset((DATA_TYPE_FLOAT, DATA_TYPE_DECIMAL)),
        ATTR_GRANULARITY,
        unless=frozenset((ATTR_GENERATOR,)),
        message="'granularity' on a <key> without generator= requires type='float' or 'decimal', not '{actual_value}'",
    ),
    Requires(
        ATTR_GRANULARITY,
        frozenset((ATTR_MIN, ATTR_MAX)),
        message="'granularity' on a <key> needs a range - add min= and/or max=",
    ),
    # generator= takes min/max/granularity only; a distribution attribute next to it would be silently ignored.
    Forbids(ATTR_DISTRIBUTION, frozenset((ATTR_GENERATOR,)), message=_KEY_DISTRIBUTION_GENERATOR_MESSAGE),
    *(Requires(attr, _KEY_RANGE_SOURCES, message=_KEY_LENGTH_MESSAGE) for attr in _KEY_LENGTH_ATTRS),
    *(
        Forbids(attr, KEY_GENERATION_REQUIRED.attrs - _KEY_RANGE_SOURCES, message=_KEY_LENGTH_MESSAGE)
        for attr in _KEY_LENGTH_ATTRS
    ),
    *(
        AllowedValuesWhen(
            ATTR_TYPE,
            frozenset((DATA_TYPE_STRING, DATA_TYPE_BINARY)),
            attr,
            unless=frozenset((ATTR_GENERATOR,)),
            message=f"'{attr}' on a <key> without generator= requires type='string' or 'binary', "
            "not '{actual_value}'",
        )
        for attr in _KEY_LENGTH_ATTRS
    ),
)
# mimeType prefixes the signature to a binary payload: type="binary" or BinaryGenerator(mime_type=...) reads it (#466).
_KEY_MIME_TYPE_MESSAGE = '\'mimeType\' on a <key> needs type="binary" or generator="BinaryGenerator"'
KEY_MIME_TYPE_CONSTRAINTS: tuple[Constraint, ...] = (
    Requires(ATTR_MIME_TYPE, _KEY_RANGE_SOURCES, message=_KEY_MIME_TYPE_MESSAGE),
    AllowedValuesWhen(
        ATTR_TYPE,
        frozenset((DATA_TYPE_BINARY,)),
        ATTR_MIME_TYPE,
        unless=frozenset((ATTR_GENERATOR,)),
        message=_KEY_MIME_TYPE_MESSAGE,
    ),
    # A script, constant, values or pattern value is not a generated payload: the signature would be ignored.
    Forbids(
        ATTR_MIME_TYPE,
        KEY_GENERATION_REQUIRED.attrs - _KEY_RANGE_SOURCES,
        message="'mimeType' on a <key> applies to a generated binary payload only: remove script=, constant=, "
        "values=, pattern=, source= or string=",
    ),
)
# The <element> runtime reads no nullQuota, mimeType or distribution; it reads a range only as the arguments of
# its generator (#465). Each of these would be ignored without a message. unique and weights work on values=.
ELEMENT_UNSUPPORTED_CONSTRAINTS: tuple[Constraint, ...] = (
    *(
        Unsupported(
            attr,
            "nullQuota and mimeType are not supported on an <element>. "
            "The element runtime does not read them and would ignore them without a message. Use a <key>.",
        )
        for attr in (ATTR_NULL_QUOTA, ATTR_MIME_TYPE)
    ),
    Unsupported(
        ATTR_DISTRIBUTION,
        "distribution is not supported on an <element>: it shapes a numeric range, and an element has no range. "
        "Use a <key>.",
    ),
)
_ELEMENT_RANGE_MESSAGE = (
    "min, max and granularity on an <element> need generator= as the only value source. "
    "The element runtime reads a range only as arguments of its generator. Use a <key> for a typed range."
)
_ELEMENT_LENGTH_MESSAGE = (
    "minLength and maxLength on an <element> need generator= as the only value source. Use a <key> for a typed length."
)
_ELEMENT_GENERATOR = frozenset((ATTR_GENERATOR,))
ELEMENT_ARGUMENT_CONSTRAINTS: tuple[Constraint, ...] = tuple(
    fact
    for attrs, message in (
        (_KEY_RANGE_ATTRS, _ELEMENT_RANGE_MESSAGE),
        (_KEY_LENGTH_ATTRS, _ELEMENT_LENGTH_MESSAGE),
    )
    for attr in attrs
    for fact in (
        Requires(attr, _ELEMENT_GENERATOR, message=message),
        Forbids(attr, KEY_GENERATION_REQUIRED.attrs - _ELEMENT_GENERATOR, message=message),
    )
)
KEY_DISTRIBUTION_NUMERIC_TYPE = AllowedValuesWhen(
    ATTR_TYPE,
    frozenset((DATA_TYPE_INT, DATA_TYPE_FLOAT, DATA_TYPE_DECIMAL)),
    ATTR_DISTRIBUTION,
    message="'distribution' on a <key> requires type='int', 'float', or 'decimal', not '{actual_value}'",
)
OUT_DATE_FORMAT_STRING_TYPE = AllowedValuesWhen(
    ATTR_TYPE,
    frozenset((DATA_TYPE_STRING,)),
    ATTR_OUT_DATE_FORMAT,
    message="when 'outDateFormat' is defined, 'type' must be omitted or 'string', not '{actual_value}'",
)


def _source_distribution_values() -> set[str]:
    """Resolve the CE source-selection vocabulary lazily from its runtime enum."""
    from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution

    return {member.value for member in SourceDistribution}


def _number_distribution_values() -> set[str]:
    """Resolve the CE numeric-range vocabulary lazily from its runtime enum."""
    from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import NumberDistribution

    return {member.value for member in NumberDistribution}


SOURCE_DISTRIBUTION_VALUES = ValidValues(ATTR_DISTRIBUTION, _source_distribution_values)
KEY_DISTRIBUTION_VALUES = ValidValues(ATTR_DISTRIBUTION, _number_distribution_values)

VARIABLE_GENERATION_REQUIRED = RequiredOneOf(
    frozenset(
        (
            ATTR_SOURCE,
            ATTR_ENTITY,
            ATTR_SCRIPT,
            ATTR_GENERATOR,
            ATTR_VALUES,
            ATTR_CONSTANT,
            ATTR_TYPE,
            ATTR_PATTERN,
            ATTR_STRING,
        )
    )
)
VARIABLE_GENERATION_EXCLUSIVE = MutuallyExclusive(
    frozenset(
        (
            ATTR_SOURCE,
            ATTR_ENTITY,
            ATTR_SCRIPT,
            ATTR_GENERATOR,
            ATTR_VALUES,
            ATTR_CONSTANT,
            ATTR_PATTERN,
            ATTR_STRING,
        )
    )
)
# A <variable> has no type= range draw: its argument attributes are the arguments of generator= only (#460).
_VARIABLE_ARGUMENT_MESSAGE = (
    "'min', 'max', 'granularity', 'minLength' and 'maxLength' on a <variable> are generator arguments: write "
    'generator="IntegerGenerator" min="1" max="9"'
)
VARIABLE_GENERATOR_ARGUMENT_CONSTRAINTS: tuple[Constraint, ...] = (
    *(
        Requires(attr, frozenset((ATTR_GENERATOR,)), message=_VARIABLE_ARGUMENT_MESSAGE)
        for attr in (*_KEY_RANGE_ATTRS, *_KEY_LENGTH_ATTRS)
    ),
    Requires(
        ATTR_GRANULARITY,
        frozenset((ATTR_MIN, ATTR_MAX)),
        message="'granularity' on a <variable> needs a range - add min= and/or max=",
    ),
)
VARIABLE_DISTRIBUTION_FORBIDS_GENERATOR = Forbids(
    ATTR_DISTRIBUTION,
    frozenset((ATTR_GENERATOR,)),
    message="'distribution' on a <variable> shapes a type= range; with generator= write it in the call: "
    'generator="IntegerGenerator(min=1, max=9, distribution=NumberDistribution.CUMULATED)"',
)
VARIABLE_STORAGE_VALUES = ValidValues(ATTR_STORAGE, ("value", "data", "iterator"))
ITERATION_SELECTOR_REQUIRES_SOURCE = Requires(
    "iterationSelector",
    frozenset((ATTR_SOURCE,)),
    lint_only=True,
    message="'iterationSelector' requires 'source'",
)

NESTED_CYCLIC_REQUIRES_SOURCE_OR_SCRIPT = Requires(
    ATTR_CYCLIC,
    frozenset((ATTR_SOURCE, ATTR_SCRIPT)),
    message="'cyclic' is only allowed when one of ('source', 'script') is defined",
)
NESTED_CYCLIC_REQUIRES_COUNT = Requires(
    ATTR_CYCLIC,
    frozenset((ATTR_COUNT, ATTR_MIN_COUNT, ATTR_MAX_COUNT)),
    message="'cyclic' on <nestedKey> requires count, minCount, or maxCount to avoid an infinite loop",
)
NESTED_LIST_REQUIRES_COUNT = RequiresWhenValue(
    ATTR_TYPE,
    frozenset((DATA_TYPE_LIST,)),
    frozenset((ATTR_COUNT, ATTR_MIN_COUNT, ATTR_MAX_COUNT)),
    unless=frozenset((ATTR_SOURCE,)),
    message="type='list' on <nestedKey> requires count, minCount, or maxCount unless source supplies the size",
)
NESTED_SCRIPT_FORBIDDEN_ATTRS: tuple[str, ...] = (
    ATTR_TYPE,
    ATTR_SOURCE,
    ATTR_SOURCE_SCRIPTED,
    ATTR_SEPARATOR,
)
NESTED_SCRIPT_FORBIDS = Forbids(ATTR_SCRIPT, frozenset(NESTED_SCRIPT_FORBIDDEN_ATTRS))
NESTED_CONDITION_RECOMMENDS_DEFAULT = Requires(
    ATTR_CONDITION,
    frozenset((ATTR_DEFAULT_VALUE,)),
    lint_only=True,
    message="conditional <nestedKey> should define defaultValue= so the output shape remains stable",
)
NESTED_SCRIPT_RECOMMENDS_DEFAULT = Requires(
    ATTR_SCRIPT,
    frozenset((ATTR_DEFAULT_VALUE,)),
    lint_only=True,
    message="scripted <nestedKey> should define defaultValue= as an explicit failure fallback",
)

ARRAY_TYPE_VALUES = ValidValues(
    ATTR_TYPE,
    frozenset((DATA_TYPE_STRING, DATA_TYPE_INT, DATA_TYPE_BOOL, DATA_TYPE_FLOAT, DATA_TYPE_LITERAL)),
)
ARRAY_VALUE_MODE_REQUIRED = RequiredOneOf(
    frozenset((ATTR_SCRIPT, ATTR_TYPE)),
    message="<array> requires script= or type=",
)
ARRAY_SCRIPT_FORBIDS_GENERATED_MODE = Forbids(
    ATTR_SCRIPT,
    frozenset((ATTR_COUNT, ATTR_TYPE)),
    message="script= on <array> cannot combine with count= or type=",
)
ARRAY_LITERAL_FORBIDS_GENERATED_MODE = ForbidsWhenValue(
    ATTR_TYPE,
    frozenset((DATA_TYPE_LITERAL,)),
    frozenset((ATTR_COUNT, ATTR_SCRIPT)),
    message="type='literal' on <array> cannot combine with count= or script=",
)
ARRAY_GENERATED_MODE_REQUIRES_COUNT = RequiresWhenValue(
    ATTR_TYPE,
    frozenset((DATA_TYPE_STRING, DATA_TYPE_INT, DATA_TYPE_BOOL, DATA_TYPE_FLOAT)),
    frozenset((ATTR_COUNT,)),
    message="non-literal <array> type requires count=",
)

EXECUTE_TYPE_VALUES = ValidValues(ATTR_TYPE, frozenset(("python", "bash", "sql")))
EXECUTE_URI_SCRIPT_EXCLUSIVE = MutuallyExclusive(
    frozenset((ATTR_URI, ATTR_SCRIPT)),
    message="<execute> accepts exactly one of uri=, inline text, or script=",
)
EXECUTE_SCRIPT_REQUIRES_TYPE = Requires(
    ATTR_SCRIPT,
    frozenset((ATTR_TYPE,)),
    message="script= on <execute> requires type=",
)

MP_PLATFORM_VALUES = ValidValues(
    ATTR_MP_PLATFORM,
    ("multiprocessing",),
    message="'mpPlatform' must be 'multiprocessing' (or omitted): the 'ray' backend was removed in 5.0",
)
GENERATE_UNIQUE_REQUIRES_SOURCE = Requires(
    ATTR_UNIQUE,
    frozenset((ATTR_SOURCE,)),
    when_true=True,
    message="'unique' on <generate>/<iterate> requires 'source'",
)
GENERATE_UNIQUE_CONSTRAINTS: tuple[Constraint, ...] = (
    GENERATE_UNIQUE_REQUIRES_SOURCE,
    UNIQUE_FORBIDS_CYCLIC,
    UNIQUE_DISTRIBUTION_RANDOM,
)


_GENERATE_RULES: tuple[Constraint, ...] = (
    EXIST_COUNT,
    COUNT_XOR_MIN,
    COUNT_XOR_MAX,
    *GENERATE_UNIQUE_CONSTRAINTS,
    *GENERATE_SOURCE_COMPANIONS,
    SOURCE_MODE_EXCLUSIVE,
    TIMESERIES_ALL_OR_NONE,
    GENERATE_OFFSET_REQUIRES_SOURCE,
    *GENERATE_ROW_SELECTION_CONSTRAINTS,
    SOURCE_DISTRIBUTION_VALUES,
    MP_PLATFORM_VALUES,
)
_KEY_RULES: tuple[Constraint, ...] = (
    WEIGHTS_REQUIRE_VALUES,
    *KEY_UNIQUE_CONSTRAINTS,
    *KEY_SOURCE_COMPANIONS,
    KEY_GENERATION_REQUIRED,
    KEY_GENERATION_EXCLUSIVE,
    KEY_TYPE_VALUES,
    KEY_DISTRIBUTION_REQUIRES_TYPE,
    KEY_DISTRIBUTION_REQUIRES_RANGE,
    KEY_DISTRIBUTION_NUMERIC_TYPE,
    KEY_DISTRIBUTION_VALUES,
    *KEY_RANGE_CONSTRAINTS,
    *KEY_MIME_TYPE_CONSTRAINTS,
    DEFAULT_VALUE_REQUIRES_SCRIPT,
    OUT_DATE_FORMAT_STRING_TYPE,
)
_ELEMENT_RULES: tuple[Constraint, ...] = (
    WEIGHTS_REQUIRE_VALUES,
    *KEY_UNIQUE_CONSTRAINTS,
    *ELEMENT_UNSUPPORTED_CONSTRAINTS,
    *KEY_SOURCE_COMPANIONS,
    KEY_GENERATION_REQUIRED,
    KEY_GENERATION_EXCLUSIVE,
    KEY_TYPE_VALUES,
    *ELEMENT_ARGUMENT_CONSTRAINTS,
    DEFAULT_VALUE_REQUIRES_SCRIPT,
    OUT_DATE_FORMAT_STRING_TYPE,
)
_VARIABLE_RULES: tuple[Constraint, ...] = (
    WEIGHTS_REQUIRE_VALUES,
    UNIQUE_REQUIRES_POOL,
    UNIQUE_FORBIDS_WEIGHTS,
    UNIQUE_FORBIDS_CYCLIC,
    UNIQUE_DISTRIBUTION_RANDOM,
    *VARIABLE_SOURCE_COMPANIONS,
    SOURCE_MODE_EXCLUSIVE,
    *GENERATOR_ENTITY_ADDONS,
    DEFAULT_VALUE_REQUIRES_SCRIPT,
    OUT_DATE_FORMAT_STRING_TYPE,
    VARIABLE_GENERATION_REQUIRED,
    VARIABLE_GENERATION_EXCLUSIVE,
    VARIABLE_STORAGE_VALUES,
    ITERATION_SELECTOR_REQUIRES_SOURCE,
    SOURCE_DISTRIBUTION_VALUES,
    *VARIABLE_GENERATOR_ARGUMENT_CONSTRAINTS,
    VARIABLE_DISTRIBUTION_FORBIDS_GENERATOR,
)
_NESTED_KEY_RULES: tuple[Constraint, ...] = (
    COUNT_XOR_MIN,
    COUNT_XOR_MAX,
    *NESTED_KEY_SOURCE_COMPANIONS,
    NESTED_CYCLIC_REQUIRES_SOURCE_OR_SCRIPT,
    NESTED_CYCLIC_REQUIRES_COUNT,
    NESTED_LIST_REQUIRES_COUNT,
    NESTED_SCRIPT_FORBIDS,
    NESTED_CONDITION_RECOMMENDS_DEFAULT,
    NESTED_SCRIPT_RECOMMENDS_DEFAULT,
    SOURCE_DISTRIBUTION_VALUES,
)
_ARRAY_RULES: tuple[Constraint, ...] = (
    ARRAY_TYPE_VALUES,
    ARRAY_VALUE_MODE_REQUIRED,
    ARRAY_SCRIPT_FORBIDS_GENERATED_MODE,
    ARRAY_LITERAL_FORBIDS_GENERATED_MODE,
    ARRAY_GENERATED_MODE_REQUIRES_COUNT,
)
_EXECUTE_RULES: tuple[Constraint, ...] = (
    EXECUTE_TYPE_VALUES,
    EXECUTE_URI_SCRIPT_EXCLUSIVE,
    EXECUTE_SCRIPT_REQUIRES_TYPE,
)
_REFERENCE_RULES: tuple[Constraint, ...] = (
    UNIQUE_FORBIDS_CYCLIC,
    UNIQUE_DISTRIBUTION_RANDOM,
    SOURCE_DISTRIBUTION_VALUES,
)
