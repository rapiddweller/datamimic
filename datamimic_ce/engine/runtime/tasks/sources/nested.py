"""Runtime source operations for nested statements."""

from datamimic_ce.engine.dsl.api import (
    DATA_TYPE_DICT,
    EL_NESTED_KEY,
    NestedKeyStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format_for,
)
from datamimic_ce.engine.io.api import (
    get_distributed_data,
    read_nested_key_source,
)
from datamimic_ce.engine.runtime.contexts.context import Context
from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_source_template
from datamimic_ce.errors import IssueCode, located_source_read, task_config_error


def load_nested_key_source(context: Context, stmt: NestedKeyStatement) -> object:
    """Resolve and load the raw source owned by one nested key."""
    source_expression = stmt.source
    if source_expression is None:
        raise task_config_error(code=IssueCode.TASK_NESTEDKEY_SOURCE_MISSING, name=stmt.name)
    source = (
        context.evaluate_python_expression(source_expression[1:-1])
        if source_expression.startswith("{") and source_expression.endswith("}")
        else source_expression
    )
    if not isinstance(source, str):
        raise task_config_error(code=IssueCode.SOURCE_EXPR_NESTED_NOT_STRING)
    source_format = source_file_format_for(EL_NESTED_KEY, source, stmt.type)
    memstore = None
    if source_format is None and stmt.type != DATA_TYPE_DICT and context.root.memstore_manager.contain(source):
        memstore = context.root.memstore_manager.get_memstore(source)
    with located_source_read(stmt.source_tag or EL_NESTED_KEY, line=stmt.source_line, source=source):
        return read_nested_key_source(
            context.root.descriptor_dir,
            source_expression,
            source,
            stmt.type,
            stmt.source_entity,
            stmt.name,
            stmt.separator if source_format is SourceFileFormat.CSV else None,
            context.root.default_separator if source_format is SourceFileFormat.CSV else "",
            stmt.cyclic,
            memstore,
        )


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
        result = get_distributed_data(result, None, stmt.cyclic, seed, stmt.distribution)
    return result
