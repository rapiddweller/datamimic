"""Plan variable source execution and retain runtime-owned policy."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum
from random import Random

from datamimic_ce.engine.dsl.api import (
    EL_VARIABLE,
    VariableStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    is_weighted_draw,
    source_file_format_for,
)
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    VariableSourceRequest,
    describe_targets,
    get_distributed_data,
    get_unique_data,
    read_values,
    select_row_iterator,
)
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.scripting.evaluation import interpolate_variables
from datamimic_ce.engine.runtime.tasks.sources.length import data_source_cache_key
from datamimic_ce.errors import (
    DescriptorLocation,
    IssueCode,
    invalid_source_error,
    located_source_read,
    task_config_error,
)


class VariableSourcePlanKind(str, Enum):  # noqa: UP042 - Preserve the existing enum string form.
    FULL_LOAD = "full_load"
    ITERATION_SELECTOR = "iteration_selector"
    ITERATOR = "iterator"
    LAZY = "lazy"
    STORAGE = "storage"


@dataclass(frozen=True)
class VariableSourcePlan:
    """Task-facing result of one planned variable source."""

    kind: VariableSourcePlanKind
    data: Iterable[object] | None = None
    selector: str | None = None
    prefix: str = ""
    suffix: str = ""


def plan_variable_source(
    context: SetupContext,
    stmt: VariableStatement,
    pagination: DataSourcePagination | None,
    *,
    force_full_pool: bool,
) -> VariableSourcePlan:
    """Plan variable source execution while keeping policy in Runtime."""
    source = stmt.source
    if source is None:
        raise task_config_error(code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED, name=stmt.name, source=stmt.source)
    with located_source_read(stmt.source_tag or EL_VARIABLE, line=stmt.source_line, source=source):
        return _plan_variable_source(context, stmt, source, pagination, force_full_pool=force_full_pool)


def _plan_variable_source(
    context: SetupContext,
    stmt: VariableStatement,
    source: str,
    pagination: DataSourcePagination | None,
    *,
    force_full_pool: bool,
) -> VariableSourcePlan:

    loads_all = stmt.distribution.needs_whole_pool(stmt.unique)
    source_format = source_file_format_for(EL_VARIABLE, source)
    separator = stmt.separator or context.default_separator

    if source_format is SourceFileFormat.WEIGHTED_CSV and (
        force_full_pool or stmt.unique or stmt.distribution is not SourceDistribution.RANDOM
    ):
        raise task_config_error(
            code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED,
            source=source,
            name=stmt.name,
            guidance="Scalar weighted CSV samples with replacement; remove unique/storage and use random distribution.",
            location=DescriptorLocation("variable", attribute="source"),
        )

    if source_format is SourceFileFormat.WEIGHTED_ENTITY_CSV and stmt.distribution is not SourceDistribution.RANDOM:
        raise task_config_error(
            code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED,
            source=source,
            name=stmt.name,
            guidance="A weighted entity file draws one row by its weight column; remove distribution.",
            location=DescriptorLocation("variable", attribute="distribution"),
        )

    weighted = is_weighted_draw(source_format)
    selector = None
    cached_length = None
    full_pool = loads_all or force_full_pool
    if not weighted and (stmt.selector is not None or stmt.iteration_selector is not None):
        if not describe_targets(context.sources, set(), source).source_is_database:
            raise task_config_error(code=IssueCode.TASK_VARIABLE_SELECTOR_ONLY_DB, name=stmt.name)
        blank = stmt.blank_selector_attribute
        if blank is not None:
            raise invalid_source_error(
                code=IssueCode.SOURCE_SELECTOR_BLANK,
                attribute=blank,
                location=DescriptorLocation(EL_VARIABLE, attribute=blank),
            )
        prefix = stmt.variable_prefix or context.default_variable_prefix
        suffix = stmt.variable_suffix or context.default_variable_suffix
        if stmt.iteration_selector is not None:
            return VariableSourcePlan(
                kind=VariableSourcePlanKind.ITERATION_SELECTOR,
                selector=stmt.selector if stmt.selector is not None else stmt.iteration_selector,
                prefix=prefix,
                suffix=suffix,
            )

        assert stmt.selector is not None
        selector = interpolate_variables(context, stmt.selector, prefix, suffix)
        full_pool = full_pool or bool(stmt.is_global_variable)
        cached_length = None if full_pool else context.data_source_len.get(data_source_cache_key(stmt))

    rng = (context.derive_seeded_rng() or Random()) if weighted else None
    data = read_values(
        context.sources,
        VariableSourceRequest(
            source=source,
            descriptor_dir=context.descriptor_dir,
            separator=separator,
            source_entity=stmt.source_entity,
            source_type=stmt.type,
            name=stmt.name,
            materialize_full_pool=full_pool,
            cyclic=bool(stmt.cyclic),
            selector=selector,
            known_length=cached_length,
            distribution=stmt.distribution,
            unique=bool(stmt.unique),
            seed=(lambda: context.stable_distribution_seed(stmt.full_name)) if loads_all and not weighted else None,
            rng=rng,
            weight_column=stmt.weight_column,
        ),
        None if force_full_pool else pagination,
    )
    if data is not None:
        kind = VariableSourcePlanKind.ITERATOR
        if force_full_pool:
            kind = VariableSourcePlanKind.STORAGE
        elif loads_all:
            kind = VariableSourcePlanKind.FULL_LOAD
        return VariableSourcePlan(kind=kind, data=data)

    if force_full_pool:
        raise task_config_error(
            code=IssueCode.TASK_VARIABLE_STORAGE_UNRESOLVABLE_SOURCE,
            name=stmt.name,
            source=source,
            storage=stmt.storage,
        )
    return VariableSourcePlan(kind=VariableSourcePlanKind.LAZY)


def load_variable_iteration_selector(
    context: Context,
    stmt: VariableStatement,
    selector: str,
    prefix: str,
    suffix: str,
) -> Iterable[object] | None:
    """Evaluate and execute one row-dependent variable selector."""
    assert stmt.source is not None
    return read_values(
        context.root.sources,
        VariableSourceRequest(
            source=stmt.source,
            descriptor_dir=context.root.descriptor_dir,
            separator=stmt.separator or context.root.default_separator,
            source_entity=stmt.source_entity,
            source_type=stmt.type,
            name=stmt.name,
            materialize_full_pool=True,
            cyclic=False,
            selector=interpolate_variables(context, selector, prefix, suffix),
        ),
        None,
    )


def load_variable_lazy_source(
    context: Context,
    stmt: VariableStatement,
    pagination: DataSourcePagination | None,
) -> Iterator[object] | None:
    """Evaluate a dynamic variable source and apply its paging/distribution contract."""
    if stmt.source is None:
        return None
    data = context.evaluate_python_expression(stmt.source)
    if not isinstance(data, Iterable):
        raise TypeError(f"Variable source for '{stmt.name}' must be iterable")
    if stmt.distribution.needs_whole_pool(stmt.unique):
        seed = context.root.stable_distribution_seed(stmt.full_name)
        selected: Iterable[object] = (
            get_unique_data(data, pagination, seed, f"<variable> '{stmt.name}'")
            if stmt.unique
            else get_distributed_data(data, pagination, stmt.cyclic, seed, stmt.distribution)
        )
        return iter(selected)
    return select_row_iterator(data, pagination, bool(stmt.cyclic))


__all__ = [
    "VariableSourcePlan",
    "VariableSourcePlanKind",
    "load_variable_iteration_selector",
    "load_variable_lazy_source",
    "plan_variable_source",
]
