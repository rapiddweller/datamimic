# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import TypeAlias

from datamimic_ce.engine.dsl.statements.base.composite_statement import CompositeStatement
from datamimic_ce.engine.dsl.statements.base.statement import Statement
from datamimic_ce.engine.dsl.statements.flow.branches.condition_statement import ConditionStatement
from datamimic_ce.engine.dsl.statements.generation.generate_statement import GenerateStatement
from datamimic_ce.engine.dsl.statements.setup.include_statement import IncludeStatement
from datamimic_ce.engine.dsl.statements.templates import resolve_variable_delimiters
from datamimic_ce.engine.dsl.statements.values.references.reference_statement import ReferenceStatement
from datamimic_ce.engine.dsl.statements.values.scalar.element_statement import ElementStatement
from datamimic_ce.engine.dsl.statements.values.scalar.key_statement import KeyStatement
from datamimic_ce.engine.dsl.statements.values.structured.nested_key_statement import NestedKeyStatement
from datamimic_ce.engine.dsl.statements.values.variables.variable_statement import VariableStatement
from datamimic_ce.engine.dsl.vocabulary.constants.convention_constants import NAME_SEPARATOR
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import is_positional_number_sequence

logger = logging.getLogger("DATAMIMIC")

StatementDeclarations: TypeAlias = Iterator[Statement]
GenerateDeclarations: TypeAlias = Iterator[GenerateStatement]


def iter_declarations(statement: CompositeStatement) -> StatementDeclarations:
    """Visit declarations in source order without following includes or execution history."""
    return _walk(statement, reverse_siblings=False)


def iter_source_descendants(
    statement: GenerateStatement, default_prefix: str
) -> Iterator[GenerateStatement | VariableStatement | NestedKeyStatement]:
    """Visit descendant sources in order, deferring row-dependent queries with their entire subtrees."""

    def defer(node: Statement) -> bool:
        if not isinstance(node, GenerateStatement):
            return False
        selector = node.source_declaration.selector
        return bool(
            selector
            and (node.needs_selector_source_count or resolve_variable_delimiters(node, default_prefix)[0] in selector)
        )

    for node in _walk(statement, reverse_siblings=False, defer=defer):
        if node is not statement and isinstance(node, GenerateStatement | VariableStatement | NestedKeyStatement):
            yield node


def _walk(
    statement: CompositeStatement, *, reverse_siblings: bool, defer: Callable[[Statement], bool] | None = None
) -> StatementDeclarations:
    pending: list[Statement] = [statement]
    while pending:
        current = pending.pop()
        if defer is not None and current is not statement and defer(current):
            continue
        yield current
        if isinstance(current, CompositeStatement):
            children = current.sub_statements
            pending.extend(children if reverse_siblings else reversed(children))


def find_positional_key(statement: GenerateStatement) -> KeyStatement | None:
    """Keep the original right-to-left diagnostic order when several keys would restart."""
    for node in _walk(statement, reverse_siblings=True):
        if isinstance(node, KeyStatement) and is_positional_number_sequence(node.distribution):
            return node
    return None


def iter_generate_statements(statement: CompositeStatement) -> GenerateDeclarations:
    """Visit generation declarations in authored order, including branches."""
    for declaration in iter_declarations(statement):
        if isinstance(declaration, GenerateStatement):
            yield declaration


@dataclass(frozen=True)
class GeneratorUse:
    expression: str
    key_database: str | None


@dataclass(frozen=True)
class GenerationFeatures:
    """Declared inputs for planning a generate and its descendants."""

    has_unique_or_composite: bool
    has_include: bool
    entities: tuple[str, ...]
    generators: tuple[GeneratorUse, ...]


def generation_features(statement: GenerateStatement) -> GenerationFeatures:
    """Collect syntax once. Runtime resolves names, live clients and worker policy."""
    constrained = False
    includes = False
    entities: list[str] = []
    generators: list[GeneratorUse] = []
    for node in iter_declarations(statement):
        if isinstance(node, GenerateStatement | KeyStatement | VariableStatement):
            constrained |= bool(node.unique)
        elif isinstance(node, ReferenceStatement):
            constrained |= bool(node.unique or node.is_composite)
        elif isinstance(node, IncludeStatement):
            includes = True

        if isinstance(node, VariableStatement) and node.entity is not None:
            entities.append(node.entity)
        if isinstance(node, KeyStatement | VariableStatement | ElementStatement) and node.generator is not None:
            generators.append(GeneratorUse(node.generator, node.database if isinstance(node, KeyStatement) else None))
    return GenerationFeatures(constrained, includes, tuple(entities), tuple(generators))


def get_nearest_generate_statement(statement: Statement) -> GenerateStatement | None:
    """Return the nearest enclosing generate; a generate itself has no enclosing result."""
    if isinstance(statement, GenerateStatement):
        return None

    parent_stmt = statement.parent_stmt
    while parent_stmt is not None:
        if isinstance(parent_stmt, GenerateStatement):
            return parent_stmt
        parent_stmt = parent_stmt.parent_stmt
    return None


def find_generate_statement_by_name(statement: Statement, entity_name: str) -> GenerateStatement | None:
    """Find a named Generate node before execution, without entering other composites."""
    if not isinstance(statement, GenerateStatement):
        return None
    if statement.name == entity_name:
        return statement
    for sub_statement in statement.sub_statements:
        result = find_generate_statement_by_name(sub_statement, entity_name)
        if result is not None:
            return result
    return None


def retrieve_sub_statement_by_fullname(statement: CompositeStatement, name: str) -> GenerateStatement | None:
    """Resolve a generate by its full name through executed conditional branches."""
    if not isinstance(statement, GenerateStatement):
        return None

    try:
        if name == statement.name:
            return statement

        segments = name.split(NAME_SEPARATOR)
        segments.pop(0)
        next_stmt_name = segments[0]
        name = NAME_SEPARATOR.join(segments)
        for sub_stmt in statement.sub_statements:
            if next_stmt_name == sub_stmt.name and isinstance(sub_stmt, CompositeStatement):
                return retrieve_sub_statement_by_fullname(sub_stmt, name)
            if isinstance(sub_stmt, CompositeStatement):
                condition_result = retrieve_executed_sub_gen_statement_by_name(sub_stmt, name)
                if condition_result:
                    return condition_result
    except IndexError as error:
        logger.error(f"Error when retrieve sub statement by fullname '{name}': {error}")
    return None


def retrieve_executed_sub_gen_statement_by_name(statement: CompositeStatement, name: str) -> GenerateStatement | None:
    """Resolve a generate through branches recorded as executed by a condition."""
    if not isinstance(statement, ConditionStatement):
        return None

    if statement.executed_statements:
        stmt_name = name.split(NAME_SEPARATOR)[0]
        for executed_statement in statement.executed_statements:
            for sub_statement in executed_statement.sub_statements:
                if stmt_name == sub_statement.name and isinstance(sub_statement, CompositeStatement):
                    return retrieve_sub_statement_by_fullname(sub_statement, name)
                if isinstance(sub_statement, ConditionStatement):
                    result_statement = retrieve_executed_sub_gen_statement_by_name(sub_statement, name)
                    if result_statement:
                        return result_statement
    else:
        logger.error(
            f"Error when retrieve sub statement: "
            f"Can't retrieve '{statement.name}' of `<condition>` because it didn't execute any element"
        )
    return None
