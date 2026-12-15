# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Resolve variable markers without evaluating the template or reading run state."""

from typing import TypeAlias

from datamimic_ce.engine.dsl.statements.generation.generate_statement import GenerateStatement
from datamimic_ce.engine.dsl.statements.setup.setup_statement import SetupStatement
from datamimic_ce.engine.dsl.statements.values.origin import ScalarStatement
from datamimic_ce.engine.dsl.statements.values.structured.nested_key_statement import NestedKeyStatement

TemplateStatement: TypeAlias = SetupStatement | GenerateStatement | ScalarStatement | NestedKeyStatement


def resolve_variable_delimiters(
    statement: TemplateStatement, default_prefix: str = "__", default_suffix: str = "__"
) -> tuple[str, str]:
    """Inherit each missing or empty marker independently from the enclosing setup."""
    if isinstance(statement, SetupStatement):
        prefix, suffix = statement.default_variable_prefix, statement.default_variable_suffix
    else:
        prefix, suffix = statement.variable_prefix, statement.variable_suffix
    return prefix or default_prefix, suffix or default_suffix
