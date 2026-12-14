"""Runtime source operations for generate statements."""

from functools import partial

from datamimic_ce.engine.dsl.api import (
    EL_GENERATE,
    GenerateStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
)
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    GenerateSourceRequest,
    read_rows,
    select_rows,
)
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.scripting.evaluation import (
    WhereCondition,
    evaluate_source_template,
    interpolate_variables,
)
from datamimic_ce.errors import DescriptorLocation, IssueCode, invalid_source_error, located_source_read


def prepare_generate_source(
    context: SetupContext | GenIterContext,
    stmt: GenerateStatement,
    *,
    page: DataSourcePagination | None = None,
    require_selector_count: bool = False,
) -> GenerateSourceRequest:
    """Build the one request that both counts and reads this statement's named source.

    The weighted-entity contract is refused here, before any cached length or source access.
    The selector stays deferred: IO renders it only after it resolved a database binding.
    """
    source = stmt.source
    assert source is not None  # callers prepare only a named source
    problem = stmt.weighted_entity_problem()
    if problem is not None:
        attribute, requirement = problem
        raise invalid_source_error(
            code=IssueCode.SOURCE_GENERATE_WEIGHTED_ENTITY_CONTRACT,
            stmt_name=stmt.full_name,
            source_str=source,
            requirement=requirement,
            location=DescriptorLocation(EL_GENERATE, attribute=attribute),
        )
    root = context.root
    declaration = stmt.source_declaration
    prefix = stmt.variable_prefix or root.default_variable_prefix
    suffix = stmt.variable_suffix or root.default_variable_suffix
    selector = (
        partial(interpolate_variables, context, declaration.selector, prefix, suffix) if declaration.selector else None
    )

    return GenerateSourceRequest(
        declaration=declaration,
        source=source,
        descriptor_dir=root.descriptor_dir,
        name=stmt.name,
        separator=declaration.separator or root.default_separator,
        source_scripted=root.source_scripted(declaration.source_scripted),
        where=None if declaration.where is None else WhereCondition(declaration.where, stmt.full_name),
        selector=selector,
        page=page,
        cyclic=stmt.cyclic,
        targets=stmt.targets,
        diagnostic_name=stmt.full_name,
        require_selector_count=require_selector_count,
    )


def load_generate_source(
    context: SetupContext | GenIterContext,
    stmt: GenerateStatement,
    pagination: DataSourcePagination | None,
) -> tuple[list[dict[str, object]], bool]:
    """Resolve one generate source; IO owns file reads and their row windows."""
    root = context.root
    declaration = stmt.source_declaration
    if stmt.source is None:
        if declaration.script is None:
            return [], False
        value = context.evaluate_python_expression(declaration.script)
        rows = value if isinstance(value, list) else [value]
        # Scripts return the whole source. The pool path has no page yet and selects later.
        return select_rows(rows, pagination, bool(stmt.cyclic) and pagination is not None, declaration.offset), True

    request = prepare_generate_source(context, stmt, page=pagination)
    with located_source_read(stmt.source_tag or EL_GENERATE, line=stmt.source_line, source=request.source):
        file_source = read_rows(root.sources, request)
    source_data: object = file_source.rows
    prefix = stmt.variable_prefix or root.default_variable_prefix
    suffix = stmt.variable_suffix or root.default_variable_suffix
    if request.source_scripted:
        if file_source.file_format in (SourceFileFormat.CSV, SourceFileFormat.WEIGHTED_ENTITY_CSV):
            evaluated_result = evaluate_source_template(root, file_source.rows, prefix, suffix)
            source_data = evaluated_result if isinstance(evaluated_result, list) else [evaluated_result]
        elif file_source.file_format is SourceFileFormat.JSON:
            try:
                source_data = evaluate_source_template(root, file_source.rows, prefix, suffix)
            except Exception as error:
                logger.debug(f"Failed to pre-evaluate source script for {stmt.full_name}: {type(error).__name__}")
        elif file_source.file_format is SourceFileFormat.XML:
            source_data = evaluate_source_template(context, file_source.rows, prefix, suffix)
    rows = source_data if isinstance(source_data, list) else [source_data]
    return rows, True
