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
from datamimic_ce.engine.runtime.contexts.context import GenerateWindow, SetupContext, SourceLengthKey
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.scripting.evaluation import WhereCondition, interpolate_variables
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    TaskConfigError,
    invalid_source_error,
    located_source_read,
)


def data_source_cache_key(stmt: Statement) -> SourceLengthKey:
    """The cached count is measured after filtering and offset. A shared product name
    and source do not identify a window. Keep the key stable across worker copies."""
    if isinstance(stmt, GenerateStatement):
        window = GenerateWindow(
            source_entity=stmt.source_entity,
            source_type=stmt.type,
            separator=stmt.separator,
            selector=stmt.selector,
            script=stmt.script,
            where=stmt.where,
            offset=stmt.offset,
            columns=stmt.columns,
            source_scripted=stmt.source_script,
        )
        return (stmt.full_name, stmt.source, window)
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
    selector_count = isinstance(stmt, GenerateStatement) and stmt.needs_selector_source_count
    if isinstance(stmt, GenerateStatement) and selector_count:
        bounded = root_ctx.bounded_generation(stmt)
        if bounded is not None and bounded.use_limit:
            selector_count = False
    # A selector-driven count belongs to each invocation and may vary with the enclosing row.
    # An outermost statement also recounts because a prior invocation can predate a source write (#641).
    if selector_count or (isinstance(ctx, SetupContext) and not ctx.within_generate):
        if source_id in root_ctx.data_source_len:
            del root_ctx.data_source_len[source_id]
    elif (cached := root_ctx.data_source_len.get(source_id)) is not None:
        return cached

    ds_len: int | None

    # Check length of script data
    if isinstance(stmt, GenerateStatement) and stmt.script is not None:
        try:
            data = ctx.evaluate_python_expression(stmt.script)
            if not isinstance(data, Sized):
                raise TypeError("Script source result has no length")
            ds_len = len(data)
        except Exception as e:
            logger.debug(f"Cannot get length of script data before generating data: {type(e).__name__}")
            return None
    # Check length of data source
    else:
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

        if isinstance(stmt, GenerateStatement):
            source_element = EL_GENERATE
            problem = stmt.weighted_entity_problem()
            if problem is not None:
                attribute, requirement = problem
                raise invalid_source_error(
                    code=IssueCode.SOURCE_GENERATE_WEIGHTED_ENTITY_CONTRACT,
                    stmt_name=stmt.full_name,
                    source_str=source_str,
                    requirement=requirement,
                    location=DescriptorLocation(EL_GENERATE, attribute=attribute),
                )
        elif isinstance(stmt, VariableStatement):
            source_element = EL_VARIABLE
        else:
            source_element = EL_NESTED_KEY

        selector = None
        iteration_selector = None
        blank = None
        if isinstance(stmt, GenerateStatement | VariableStatement):
            blank = stmt.blank_selector_attribute
            prefix = stmt.variable_prefix or root_ctx.default_variable_prefix
            suffix = stmt.variable_suffix or root_ctx.default_variable_suffix
            raw_selector = stmt.selector

            if raw_selector:

                def selector() -> str:
                    return interpolate_variables(ctx, raw_selector, prefix, suffix)

            if isinstance(stmt, VariableStatement) and stmt.iteration_selector:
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
            ds_len = count_source(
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
                    where=(
                        WhereCondition(stmt.where, stmt.full_name)
                        if isinstance(stmt, GenerateStatement) and stmt.where is not None
                        else None
                    ),
                    columns=stmt.columns if isinstance(stmt, GenerateStatement) else None,
                    blank_selector_attribute=blank,
                    source_scripted=root_ctx.source_scripted(stmt.source_script)
                    if isinstance(stmt, GenerateStatement)
                    else False,
                    require_selector_count=selector_count,
                    weight_column=stmt.weight_column if isinstance(stmt, VariableStatement) else None,
                ),
                root_ctx.sources,
            )
        if ds_len is None:
            return None

    # 3: Set length of data source. offset= shrinks the available window - the count
    # default and the count-above-source warning must both see the post-offset size.
    if isinstance(stmt, GenerateStatement) and stmt.offset:
        ds_len = max(0, ds_len - stmt.offset)
    root_ctx.data_source_len[source_id] = ds_len
    return ds_len
