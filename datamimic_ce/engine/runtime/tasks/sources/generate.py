"""Runtime source operations for generate statements."""

from datamimic_ce.engine.dsl.api import (
    EL_GENERATE,
    GenerateStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
)
from datamimic_ce.engine.io.api import DataSourcePagination, GenerateSourceRequest, read_rows, select_rows
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.scripting.evaluation import (
    WhereCondition,
    evaluate_source_template,
    interpolate_variables,
)
from datamimic_ce.errors import located_source_read


def load_generate_source(
    context: SetupContext | GenIterContext,
    stmt: GenerateStatement,
    source: str | None,
    separator: str,
    source_scripted: bool,
    pagination: DataSourcePagination | None,
) -> tuple[list[dict[str, object]], bool]:
    """Resolve one generate source; IO owns file reads and their row windows."""
    build_from_source = True
    source_data: object = []
    root = context.root
    prefix = stmt.variable_prefix or root.default_variable_prefix
    suffix = stmt.variable_suffix or root.default_variable_suffix
    if source is None:
        if stmt.script is None:
            build_from_source = False
        else:
            value = context.evaluate_python_expression(stmt.script)
            rows = value if isinstance(value, list) else [value]
            # Scripts return the whole source. The pool path has no page yet and selects later.
            return select_rows(rows, pagination, bool(stmt.cyclic) and pagination is not None, stmt.offset), True
    else:

        def render_selector() -> str | None:
            return interpolate_variables(context, stmt.selector, prefix, suffix) if stmt.selector else None

        with located_source_read(stmt.source_tag or EL_GENERATE, line=stmt.source_line, source=source):
            file_source = read_rows(
                root.sources,
                GenerateSourceRequest(
                    source=source,
                    descriptor_dir=root.descriptor_dir,
                    name=stmt.name,
                    source_entity=stmt.source_entity,
                    source_type=stmt.type,
                    separator=separator,
                    where=None if stmt.where is None else WhereCondition(stmt.where, stmt.full_name),
                    columns=stmt.columns,
                    page=pagination,
                    offset=stmt.offset,
                    cyclic=stmt.cyclic,
                    selector=render_selector,
                    targets=stmt.targets,
                    diagnostic_name=stmt.full_name,
                ),
            )
        source_data = file_source.rows
        if file_source.file_format is SourceFileFormat.CSV and source_scripted:
            evaluated_result = evaluate_source_template(root, source_data, prefix, suffix)
            source_data = evaluated_result if isinstance(evaluated_result, list) else [evaluated_result]
        elif file_source.file_format is SourceFileFormat.JSON and source_scripted:
            try:
                source_data = evaluate_source_template(root, source_data, prefix, suffix)
            except Exception as error:
                logger.debug(f"Failed to pre-evaluate source script for {stmt.full_name}: {type(error).__name__}")
        elif file_source.file_format is SourceFileFormat.XML and source_scripted:
            source_data = evaluate_source_template(context, source_data, prefix, suffix)
    rows = source_data if isinstance(source_data, list) else [source_data]
    return rows, build_from_source
