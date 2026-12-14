"""Runtime source operations for nested statements."""

import copy
from itertools import islice
from typing import TypeVar

from datamimic_ce.engine.dsl.api import (
    EL_NESTED_KEY,
    NestedKeyStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import nested_source_expression
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    NestedSourceRequest,
    read_nested,
    select_pool,
    select_row_iterator,
)
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_source_template
from datamimic_ce.errors import IssueCode, located_source_read, task_config_error


def load_nested_key_source(context: Context, stmt: NestedKeyStatement) -> object:
    """Resolve and load the raw source owned by one nested key."""
    source_expression = stmt.source
    if source_expression is None:
        raise task_config_error(code=IssueCode.TASK_NESTEDKEY_SOURCE_MISSING, name=stmt.name)
    expression = nested_source_expression(source_expression)
    source = context.evaluate_python_expression(expression) if expression is not None else source_expression
    if not isinstance(source, str):
        raise task_config_error(code=IssueCode.SOURCE_EXPR_NESTED_NOT_STRING)
    root = context.root
    with located_source_read(stmt.source_tag or EL_NESTED_KEY, line=stmt.source_line, source=source):
        return read_nested(
            root.sources,
            NestedSourceRequest(
                expression=source_expression,
                source=source,
                descriptor_dir=root.descriptor_dir,
                source_type=stmt.type,
                source_entity=stmt.source_entity,
                name=stmt.name,
                separator=stmt.separator,
                default_separator=root.default_separator,
                cyclic=stmt.cyclic,
            ),
        )


_T = TypeVar("_T")


def window_nested_key_rows(data: list[_T], count: int | None, cyclic: bool | None) -> list[_T]:
    """Select the count-bounded execution window from evaluated nested rows."""
    size = len(data) if count is None else count if cyclic else min(count, len(data))
    iterator = select_row_iterator(data, DataSourcePagination(0, size), bool(cyclic))
    return [copy.deepcopy(row) for row in islice(iterator, size)] if cyclic else list(iterator)


def finalize_nested_key_source(
    context: Context,
    stmt: NestedKeyStatement,
    data: object,
) -> object:
    """Apply nested-key source templating and distribution in one boundary owner."""
    result = data
    if context.root.source_scripted(stmt.source_script):
        prefix = stmt.variable_prefix or context.root.default_variable_prefix
        suffix = stmt.variable_suffix or context.root.default_variable_suffix
        evaluated = evaluate_source_template(context, result, prefix, suffix)
        if not isinstance(evaluated, list | dict):
            raise task_config_error(
                code=IssueCode.TASK_NESTEDKEY_RESULT_TYPE,
                name=stmt.name,
                script="configured source template",
                value_type=type(evaluated).__name__,
            )
        result = evaluated
    if isinstance(result, list) and stmt.distribution.loads_all:
        seed = context.root.get_distribution_seed()
        result = select_pool(
            result,
            None,
            distribution=stmt.distribution,
            cyclic=stmt.cyclic,
            seed=seed,
            unique=False,
            label=f"<nestedKey> '{stmt.name}'",
        )
    return result
