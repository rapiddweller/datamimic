# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""CE inline value-list interpretation shared by parsing and execution."""

import ast
import keyword
import re
from collections.abc import Iterable, Sized
from types import EllipsisType
from typing import TYPE_CHECKING, TypeAlias

from typing_extensions import TypeAliasType

if TYPE_CHECKING:
    ParsedLiteral: TypeAlias = (
        None
        | bool
        | int
        | float
        | complex
        | str
        | bytes
        | EllipsisType
        | tuple["ParsedLiteral", ...]
        | list["ParsedLiteral"]
        | dict["ParsedLiteral", "ParsedLiteral"]
        | set["ParsedLiteral"]
        | frozenset["ParsedLiteral"]
    )
else:
    ParsedLiteral = TypeAliasType(
        "ParsedLiteral",
        None
        | bool
        | int
        | float
        | complex
        | str
        | bytes
        | EllipsisType
        | tuple["ParsedLiteral", ...]
        | list["ParsedLiteral"]
        | dict["ParsedLiteral", "ParsedLiteral"]
        | set["ParsedLiteral"]
        | frozenset["ParsedLiteral"],
    )

# Two or more comma-separated ASCII names: letters, digits and underscore, no digit first, no spaces.
_PLAIN_NAMES = r"[A-Za-z_][A-Za-z0-9_]*(?:,[A-Za-z_][A-Za-z0-9_]*)+"


def parse_literal_values(expression: str) -> ParsedLiteral:
    # Keep literal_eval's arbitrary literal types; existing runtime modes interpret them.
    values: ParsedLiteral
    try:
        values = ast.literal_eval(expression)
    except (ValueError, SyntaxError):
        # A list of plain ASCII names (LOW,MEDIUM,HIGH) can only mean strings; a keyword such as True would be a
        # string here and a bool in True,False, so it keeps the list an error.
        if re.fullmatch(_PLAIN_NAMES, expression) and not any(map(keyword.iskeyword, expression.split(","))):
            return tuple(expression.split(","))
        raise
    if not isinstance(values, Iterable) and values is not None:
        return (values,)
    return values


class InvalidWeights(ValueError):
    """The weights cannot be used with the declared population."""


class WeightCountMismatch(InvalidWeights):
    """The weights must align with the parsed population, including repeated values."""

    def __init__(self, weight_count: int, value_count: int) -> None:
        self.weight_count = weight_count
        self.value_count = value_count
        super().__init__(weight_count, value_count)


def parse_literal_weights(expression: str, values: ParsedLiteral) -> list[float]:
    """Read inline relative weights without consuming the run's random stream."""
    try:
        literal: ParsedLiteral = ast.literal_eval(expression)
        # Iterating a mapping would use its keys. A string would assign a weight per character.
        if isinstance(literal, int | float):
            literal = (literal,)
        if not isinstance(literal, tuple | list):
            raise ValueError
        weights: list[float] = []
        for item in literal:
            if isinstance(item, bool) or not isinstance(item, int | float | str):
                raise ValueError
            weights.append(float(item))
    except (SyntaxError, ValueError, TypeError, OverflowError):
        raise InvalidWeights("Expected numeric weights") from None
    # A standalone None is the constant null mode. None inside a list is a real choice.
    if isinstance(values, Sized) and len(weights) != len(values):
        raise WeightCountMismatch(len(weights), len(values))
    if any(w < 0 for w in weights) or not 0 < sum(weights) < float("inf"):
        raise InvalidWeights("Weights must be non-negative with a finite positive total")
    return weights
