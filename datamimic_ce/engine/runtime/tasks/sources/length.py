"""Runtime source operations for length statements."""

from collections.abc import Sized

from datamimic_ce.engine.dsl.api import (
    ATTR_COLUMNS,
    ATTR_COUNT,
    ATTR_CYCLIC,
    ATTR_DISTRIBUTION,
    ATTR_OFFSET,
    ATTR_SOURCE_SCRIPTED,
    ATTR_UNIQUE,
    ATTR_WEIGHT_COLUMN,
    ATTR_WHERE,
    EL_GENERATE,
    EL_NESTED_KEY,
    EL_VARIABLE,
    GenerateStatement,
    NestedKeyStatement,
    ReferenceStatement,
    Statement,
    VariableStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format,
)
from datamimic_ce.engine.io.api import (
    CountSourceRequest,
    count_source,
)
from datamimic_ce.engine.runtime.contexts.context import SetupContext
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


def data_source_cache_key(stmt: Statement) -> tuple[str | None, str | None, str | None]:
    """Cache key for a statement's data-source length. Statements may SHARE a name (e.g. three
    <iterate name='db_product'> feeding one table from different sources), so the key must
    include the source and the where= condition - keyed without them, the second statement inherits
    the first one's length and silently truncates its rows. A tuple key on real statement types, no
    string concatenation, no duck-typing."""
    if isinstance(stmt, GenerateStatement):
        return (stmt.full_name, stmt.source, stmt.where)
    if isinstance(stmt, VariableStatement | NestedKeyStatement):
        return (stmt.full_name, stmt.source, None)
    return (stmt.full_name, None, None)


def _refuse_weighted_entity(stmt: GenerateStatement, source: str, requirement: str, attribute: str) -> None:
    raise invalid_source_error(
        code=IssueCode.SOURCE_GENERATE_WEIGHTED_ENTITY_CONTRACT,
        stmt_name=stmt.full_name,
        source_str=source,
        requirement=requirement,
        location=DescriptorLocation(EL_GENERATE, attribute=attribute),
    )


def refuse_weighted_entity_contract(stmt: GenerateStatement, source: str) -> None:
    """A .wgt.ent.csv source draws count rows by weightColumn with replacement. The statement must name both and
    set nothing that the draw ignores; weightColumn on any other source is ignored too. Same contract as EE."""
    if source_file_format(source) is not SourceFileFormat.WEIGHTED_ENTITY_CSV:
        if stmt.weight_column is not None:
            _refuse_weighted_entity(
                stmt, source, "sets weightColumn, which applies to a .wgt.ent.csv source only", ATTR_WEIGHT_COLUMN
            )
        return
    if stmt.weight_column is None:
        _refuse_weighted_entity(stmt, source, "requires the weightColumn attribute", ATTR_WEIGHT_COLUMN)
    if stmt.count is None:
        _refuse_weighted_entity(stmt, source, "requires an explicit count: the draw has no end of its own", ATTR_COUNT)
    if stmt.distribution is not SourceDistribution.RANDOM:
        _refuse_weighted_entity(
            stmt, source, "draws by weight: remove distribution, it cannot select another order", ATTR_DISTRIBUTION
        )
    ignored = (
        (ATTR_UNIQUE, bool(stmt.unique)),
        (ATTR_CYCLIC, bool(stmt.cyclic)),
        (ATTR_OFFSET, bool(stmt.offset)),
        (ATTR_WHERE, stmt.where is not None),
        (ATTR_COLUMNS, stmt.columns is not None),
        # Only an explicit sourceScripted is refused: the setup-wide default must not break a weighted source.
        (ATTR_SOURCE_SCRIPTED, bool(stmt.source_script)),
    )
    for attribute, is_set in ignored:
        if is_set:
            _refuse_weighted_entity(stmt, source, f"draws by weight: the draw ignores {attribute}", attribute)


def forget_written_source_lengths(root_ctx: SetupContext, written: set[str]) -> None:
    """Drop the cached length of every source that a page export just wrote to (a table or a memstore): an inner
    statement of the next page counts it again instead of keeping the length of the first row (#641)."""
    for key in [key for key in root_ctx.data_source_len if key[1] in written]:
        del root_ctx.data_source_len[key]


def needs_selector_source_count(stmt: GenerateStatement) -> bool:
    """Whether the selector determines this generate invocation's row count."""
    return bool(stmt.selector) and stmt.count is None and stmt.min_count is None and stmt.max_count is None


def set_data_source_length(ctx: SetupContext | GenIterContext, stmt: Statement) -> None:
    """
    Calculate length of data source then save into context
    :param ctx:
    :param stmt:
    :return:
    """
    # TODO: consider to paginate source of element "reference"
    if isinstance(stmt, ReferenceStatement):
        return
    if not isinstance(stmt, GenerateStatement | VariableStatement | NestedKeyStatement):
        return

    root_ctx = ctx.root
    source_id = data_source_cache_key(stmt)
    selector_count = isinstance(stmt, GenerateStatement) and needs_selector_source_count(stmt)
    # A selector-driven count belongs to each invocation and may vary with the enclosing row.
    # An outermost statement also recounts because a prior invocation can predate a source write (#641).
    if selector_count or (isinstance(ctx, SetupContext) and not ctx.within_generate):
        if source_id in root_ctx.data_source_len:
            del root_ctx.data_source_len[source_id]
    elif root_ctx.data_source_len.get(source_id, None) is not None:
        return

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
            return
    # Check length of data source
    else:
        source_str = stmt.source
        if source_str is None:
            return
        # Try to evaluate script as source string
        # Ignore to check scripted source if eval failed in pre-execute task
        if isinstance(stmt, NestedKeyStatement) and source_str.startswith("{") and source_str.endswith("}"):
            try:
                evaluated_source = ctx.evaluate_python_expression(source_str[1:-1])
            except Exception:
                return
            if not isinstance(evaluated_source, str):
                return
            source_str = evaluated_source

        if isinstance(stmt, GenerateStatement):
            source_element = EL_GENERATE
            refuse_weighted_entity_contract(stmt, source_str)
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
            return

    # 3: Set length of data source. offset= shrinks the available window - the count
    # default and the count-above-source warning must both see the post-offset size.
    if isinstance(stmt, GenerateStatement) and stmt.offset:
        ds_len = max(0, ds_len - stmt.offset)
    root_ctx.data_source_len[source_id] = ds_len
