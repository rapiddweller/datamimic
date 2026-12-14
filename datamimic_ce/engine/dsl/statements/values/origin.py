# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve the authored value producer independently of a run or row."""

from enum import Enum
from typing import TypeAlias

from datamimic_ce.engine.dsl.statements.values.scalar.element_statement import ElementStatement
from datamimic_ce.engine.dsl.statements.values.scalar.key_statement import KeyStatement
from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement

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


def value_origin(statement: ScalarStatement) -> tuple[ValueKind, str] | None:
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
