# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve scalar producers and their inline choices independently of a run or row."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TypeAlias

from datamimic_ce.engine.dsl.statements.values.scalar.element_statement import ElementStatement
from datamimic_ce.engine.dsl.statements.values.scalar.key_statement import KeyStatement
from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import DATA_TYPE_STRING
from datamimic_ce.engine.dsl.vocabulary.value_literals import ParsedLiteral, parse_literal_values, parse_literal_weights

ChoicePopulation: TypeAlias = Sequence[ParsedLiteral]
ScalarStatement: TypeAlias = KeyStatement | ElementStatement | VariableStatement


class ValueKind(Enum):
    VARIABLE_SOURCE = "variable_source"
    ENTITY = "entity"
    SCRIPT = "script"
    CONSTANT = "constant"
    STRING = "string"
    VALUES = "values"
    GENERATOR = "generator"
    WEIGHTED_SOURCE = "weighted_source"
    PATTERN = "pattern"
    RANGE = "range"
    RANDOM = "random"


def _value_origin(statement: ScalarStatement) -> tuple[ValueKind, str] | None:
    """Select the declared producer and its unevaluated input. Empty text is still a declaration."""
    if isinstance(statement, VariableStatement):
        if statement.source is not None:
            return ValueKind.VARIABLE_SOURCE, statement.source
        if statement.entity is not None:
            return ValueKind.ENTITY, statement.entity
    if statement.script is not None:
        return ValueKind.SCRIPT, statement.script
    if statement.constant is not None:
        return ValueKind.CONSTANT, statement.constant
    if statement.string is not None:
        return ValueKind.STRING, statement.string
    if statement.values is not None:
        return ValueKind.VALUES, statement.values
    if statement.generator is not None:
        return ValueKind.GENERATOR, statement.generator
    if statement.source is not None:
        return ValueKind.WEIGHTED_SOURCE, statement.source
    if statement.pattern is not None:
        return ValueKind.PATTERN, statement.pattern
    if isinstance(statement, KeyStatement) and (call := statement.range_generator()) is not None:
        return ValueKind.RANGE, call
    if statement.type is not None:
        return ValueKind.RANDOM, statement.type
    return None


def _choices(
    expression: str, weights: str | None, unique: bool
) -> tuple[ChoicePopulation | set[ParsedLiteral] | None, list[float] | None]:
    values = parse_literal_values(expression)
    relative = None if weights is None else parse_literal_weights(weights, values)
    if values is None:
        return None, relative
    # An empty unique cursor still reports exhaustion with the requested field and row context.
    if not values and not unique:
        raise ValueError("An inline choice needs at least one value")
    if isinstance(values, dict):
        if unique:
            return tuple(values), relative
        # A draw indexes by integer position, independent of mapping insertion order.
        try:
            return tuple(values[index] for index in range(len(values))), relative
        except KeyError:
            raise ValueError("Indexed choices need consecutive keys starting at zero") from None
    if isinstance(values, set) and unique:
        return values, relative
    if isinstance(values, Sequence):
        return values, relative
    raise ValueError("An inline choice needs an indexable population")


@dataclass(frozen=True, slots=True)
class ScalarDeclaration:
    """Bind the producer once. Read conversion settings from the live statement."""

    _statement: ScalarStatement
    origin: tuple[ValueKind, str] | None

    @property
    def converter(self) -> str | None:
        return self._statement.converter

    @property
    def in_date_format(self) -> str | None:
        return self._statement.in_date_format

    @property
    def out_date_format(self) -> str | None:
        return self._statement.out_date_format

    @property
    def target_type(self) -> str | None:
        declared = self._statement.type
        if declared is None and self.origin is not None and self.origin[0] is ValueKind.PATTERN:
            return DATA_TYPE_STRING
        return declared

    @property
    def decimal_granularity(self) -> str | None:
        if isinstance(self._statement, KeyStatement):
            return self._statement.generator_arguments.granularity
        return None

    def generator_attributes(self) -> list[tuple[str, str, str]]:
        return self._statement.generator_arguments.written()

    def choices(self) -> tuple[ChoicePopulation | None, list[float] | None]:
        """Resolve only this producer's own alternatives and weights."""
        if self.origin is None or self.origin[0] is not ValueKind.VALUES:
            raise ValueError("Inline choices require a values declaration")
        values, weights = _choices(self.origin[1], self._statement.weights, bool(self._statement.unique))
        return tuple(values) if isinstance(values, set) else values, weights


def scalar_declaration(statement: ScalarStatement) -> ScalarDeclaration:
    return ScalarDeclaration(statement, _value_origin(statement))


def value_vocabulary(expression: str, *, weights: str | None = None, unique: bool = False) -> ChoicePopulation:
    """Describe the declared alternatives in stable order for lint and acceptance."""
    values, _ = _choices(expression, weights, unique)
    if values is None:
        return (None,)
    if not values:
        raise ValueError("Value vocabulary must not be empty")
    return sorted(values, key=repr) if isinstance(values, set) else values
