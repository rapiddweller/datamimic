"""Runtime source operations for length statements."""

from collections.abc import Sized

from datamimic_ce.engine.dsl.api import (
    EL_GENERATE,
    EL_NESTED_KEY,
    EL_VARIABLE,
    GenerateStatement,
    NestedKeyStatement,
    Statement,
    VariableStatement,
)
from datamimic_ce.engine.io.api import (
    CountSourceRequest,
    count_source,
)
from datamimic_ce.engine.runtime.contexts.context import SetupContext, SourceLengthKey
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.scripting.evaluation import interpolate_variables
from datamimic_ce.engine.runtime.tasks.sources.generate import prepare_generate_source
from datamimic_ce.errors import TaskConfigError, located_source_read


def data_source_cache_key(stmt: Statement) -> SourceLengthKey:
    """The cached count is measured after filtering and offset. A shared product name
    and source do not identify a window. Keep the key stable across worker copies."""
    if isinstance(stmt, GenerateStatement):
        return (stmt.full_name, stmt.source, stmt.source_declaration)
    if isinstance(stmt, VariableStatement | NestedKeyStatement):
        return (stmt.full_name, stmt.source, None)
    return (stmt.full_name, None, None)


def forget_written_source_lengths(root_ctx: SetupContext, dispatched: set[GenerateStatement]) -> None:
    """Drop the cached length of every source that a page export just wrote to (a table or a memstore): an inner
    statement of the next page counts it again instead of keeping the length of the first row (#641)."""
    # A nested producer can write the same client as a sibling reads. Resolve once per distinct
    # producer on this page, including spellings such as db() and db.upsert.
    written = {client for stmt in dispatched for client in stmt.target_client_ids}
    for key in [key for key in root_ctx.data_source_len if key[1] in written]:
        del root_ctx.data_source_len[key]


def set_data_source_length(ctx: SetupContext | GenIterContext, stmt: Statement) -> int | None:
    """Return this statement's measurement and retain it for nested invocations."""
    if not isinstance(stmt, GenerateStatement | VariableStatement | NestedKeyStatement):
        return None

    root_ctx = ctx.root
    source_id = data_source_cache_key(stmt)
    selector_count = _needs_selector_count(root_ctx, stmt)
    # Validate weighted sources even on cache hits. A named source takes precedence over a script.
    request = None
    if isinstance(stmt, GenerateStatement) and stmt.source is not None:
        request = prepare_generate_source(ctx, stmt, require_selector_count=selector_count)

    # Selectors depend on the enclosing row. Outermost calls can follow a source write (#641).
    if selector_count or (isinstance(ctx, SetupContext) and not ctx.within_generate):
        root_ctx.data_source_len.pop(source_id, None)
    elif (cached := root_ctx.data_source_len.get(source_id)) is not None:
        return cached

    if request is not None:
        with located_source_read(stmt.source_tag or EL_GENERATE, line=stmt.source_line, source=request.source):
            length = count_source(request, root_ctx.sources)
    elif isinstance(stmt, GenerateStatement):
        length = _script_length(ctx, stmt)
    else:
        length = _field_length(ctx, stmt)
    if length is not None:
        root_ctx.data_source_len[source_id] = length
    return length


def _needs_selector_count(root: SetupContext, stmt: Statement) -> bool:
    if not isinstance(stmt, GenerateStatement) or not stmt.needs_selector_source_count:
        return False
    bounded = root.bounded_generation(stmt)
    return bounded is None or not bounded.use_limit


def _script_length(ctx: SetupContext | GenIterContext, stmt: GenerateStatement) -> int | None:
    script = stmt.source_declaration.script
    if script is None:
        return None
    try:
        data = ctx.evaluate_python_expression(script)
        if not isinstance(data, Sized):
            raise TypeError("Script source result has no length")
        ds_len = len(data)
    except Exception as e:
        logger.debug(f"Cannot get length of script data before generating data: {type(e).__name__}")
        return None
    # IO already applies the offset for named sources.
    return max(0, ds_len - stmt.source_declaration.offset)


def _field_source(ctx: SetupContext | GenIterContext, stmt: VariableStatement | NestedKeyStatement) -> str | None:
    source_str = stmt.source
    if source_str is None:
        return None
    # Try to evaluate script as source string
    # Ignore to check scripted source if eval failed in pre-execute task
    if isinstance(stmt, NestedKeyStatement) and source_str.startswith("{") and source_str.endswith("}"):
        try:
            evaluated_source = ctx.evaluate_python_expression(source_str[1:-1])
        except Exception:
            return None
        if not isinstance(evaluated_source, str):
            return None
        source_str = evaluated_source

    return source_str


def _field_length(ctx: SetupContext | GenIterContext, stmt: VariableStatement | NestedKeyStatement) -> int | None:
    source_str = _field_source(ctx, stmt)
    if source_str is None:
        return None
    root_ctx = ctx.root
    source_element = EL_VARIABLE if isinstance(stmt, VariableStatement) else EL_NESTED_KEY
    selector = None
    iteration_selector = None
    blank = None
    weight_column = None
    if isinstance(stmt, VariableStatement):
        blank = stmt.blank_selector_attribute
        weight_column = stmt.weight_column
        prefix = stmt.variable_prefix or root_ctx.default_variable_prefix
        suffix = stmt.variable_suffix or root_ctx.default_variable_suffix
        raw_selector = stmt.selector

        if raw_selector:

            def selector() -> str:
                return interpolate_variables(ctx, raw_selector, prefix, suffix)

        if stmt.iteration_selector:
            raw_iteration_selector = stmt.iteration_selector

            def iteration_selector() -> str | None:
                try:
                    return interpolate_variables(ctx, raw_iteration_selector, prefix, suffix)
                except TaskConfigError:
                    # Current-row names are unavailable while scanning the tree before generation.
                    logger.debug("Defer row-dependent iterationSelector for '%s' to the read", stmt.full_name)
                    return None

    # The length pass reads the file before the statement runs, so a missing file names the statement.
    with located_source_read(stmt.source_tag or source_element, line=stmt.source_line, source=source_str):
        return count_source(
            CountSourceRequest(
                source=source_str,
                diagnostic_name=stmt.full_name or stmt.name,
                descriptor_dir=root_ctx.descriptor_dir,
                element=source_element,
                source_type=stmt.type,
                source_entity=stmt.source_entity,
                name=stmt.name,
                separator=stmt.separator,
                default_separator=root_ctx.default_separator,
                selector=selector,
                iteration_selector=iteration_selector,
                blank_selector_attribute=blank,
                weight_column=weight_column,
            ),
            root_ctx.sources,
        )
