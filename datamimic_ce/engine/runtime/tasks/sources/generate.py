"""Runtime source operations for generate statements."""

from datamimic_ce.engine.dsl.api import (
    EL_GENERATE,
    GenerateStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
)
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    GenerateFileSourceRequest,
    has_mongodb_upsert_target,
    read_generate_database_source,
    read_generate_file_source,
    read_generate_memstore_source,
    resolve_source_entity,
)
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.logging import logger
from datamimic_ce.engine.runtime.scripting.evaluation import (
    WhereCondition,
    evaluate_source_template,
    interpolate_variables,
)
from datamimic_ce.errors import IssueCode, MissingSourceError, invalid_source_error, locate_missing_source


def load_generate_source(
    context: SetupContext | GenIterContext,
    stmt: GenerateStatement,
    source: str | None,
    separator: str,
    source_scripted: bool,
    start_idx: int | None,
    end_idx: int | None,
    pagination: DataSourcePagination | None,
) -> tuple[list[dict], bool]:
    """Resolve one generate source; IO owns file reads and their row windows."""
    build_from_source = True
    source_data: object = []
    root = context.root
    prefix = stmt.variable_prefix or root.default_variable_prefix
    suffix = stmt.variable_suffix or root.default_variable_suffix
    try:
        file_source = (
            read_generate_file_source(
                GenerateFileSourceRequest(
                    source,
                    root.descriptor_dir,
                    stmt.full_name,
                    separator,
                    stmt.cyclic,
                    start_idx,
                    end_idx,
                    stmt.offset,
                    resolve_source_entity(stmt.source_entity, stmt.type, stmt.name),
                    None if stmt.where is None else WhereCondition(stmt.where, stmt.full_name),
                    stmt.columns,
                )
            )
            if source is not None
            else None
        )
    except MissingSourceError as error:
        locate_missing_source(error, element_tag=EL_GENERATE, line=stmt.source_line, source=source or "")
        raise

    if source is None:
        if stmt.script is None:
            build_from_source = False
        else:
            source_data = context.evaluate_python_expression(stmt.script)
    elif file_source is not None:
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
    elif root.memstore_manager.contain(source):
        if stmt.offset:
            raise invalid_source_error(
                code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_MEMSTORE, stmt_name=stmt.full_name, source_str=source
            )
        source_data = read_generate_memstore_source(
            root.memstore_manager.get_memstore(source),
            resolve_source_entity(stmt.source_entity, stmt.type, stmt.name),
            pagination,
            stmt.cyclic,
        )
    elif root.clients.get(source) is not None:
        if stmt.offset:
            raise invalid_source_error(
                code=IssueCode.GENERATE_OFFSET_UNSUPPORTED_DATABASE_CLIENT, stmt_name=stmt.full_name, source_str=source
            )
        client = root.clients[source]
        rendered_selector = interpolate_variables(root, stmt.selector or "", prefix, suffix)
        source_data = read_generate_database_source(
            client,
            rendered_selector if stmt.selector else None,
            resolve_source_entity(stmt.source_entity, stmt.type, stmt.name),
            stmt.source_entity or stmt.type,
            pagination,
            has_mongodb_upsert_target(stmt.targets, root.clients),
        )
    else:
        raise invalid_source_error(code=IssueCode.SOURCE_CLIENT_UNSUPPORTED, client_type=source)

    rows = source_data if isinstance(source_data, list) else [source_data]
    return rows, build_from_source
