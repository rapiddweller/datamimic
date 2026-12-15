"""Plan variable source execution and retain runtime-owned policy."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from enum import Enum, StrEnum
from itertools import count, repeat
from random import Random

from datamimic_ce.engine.dsl.api import (
    EL_VARIABLE,
    VariableStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    is_weighted_draw,
    source_file_format_for,
    variable_source_conflict,
)
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    VariableSourceRequest,
    read_values,
    select_variable_values,
)
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.scripting.evaluation import DotableDict, interpolate_variables
from datamimic_ce.engine.runtime.tasks.sources.length import data_source_cache_key
from datamimic_ce.engine.runtime.tasks.values.variable.iterator import VariableIterator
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
    """Public Python value documented in the 4.3 to 5.0 import table.

    The execution reader owns live state separately. Constructing this value
    never opens a source or advances an iterator.
    """

    kind: VariableSourcePlanKind
    data: Iterable[object] | None = None
    selector: str | None = None
    prefix: str = ""
    suffix: str = ""


class _Storage(StrEnum):
    VALUE = "value"
    DATA = "data"
    ITERATOR = "iterator"


@dataclass(frozen=True, slots=True)
class _IterationSelector:
    """Render a fresh selector against each generated row."""

    statement: VariableStatement
    selector: str
    prefix: str
    suffix: str

    def read(self, context: Context) -> Iterable[object] | None:
        stmt = self.statement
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
                selector=interpolate_variables(context, self.selector, self.prefix, self.suffix),
            ),
            None,
        )


@dataclass(frozen=True, slots=True)
class _DeferredValues:
    """Open an expression once, when the first row context exists."""

    request: VariableSourceRequest
    page: DataSourcePagination | None

    def open(self, context: Context) -> Iterator[object]:
        data = context.evaluate_python_expression(self.request.source)
        if not isinstance(data, Iterable):
            raise TypeError(f"Variable source for '{self.request.name}' must be iterable")
        return iter(select_variable_values(data, self.request, self.page))


@dataclass(slots=True)
class VariableSource:
    """One reader per task. Expressions open once, iteration selectors run on every row."""

    _values: Iterator[object] | _IterationSelector | _DeferredValues

    @property
    def supports_templates(self) -> bool:
        return not isinstance(self._values, _IterationSelector)

    def read(self, context: Context) -> object:
        if isinstance(self._values, _IterationSelector):
            return self._values.read(context)
        if isinstance(self._values, _DeferredValues):
            self._values = self._values.open(context)
        return next(self._values)


def plan_variable_source(
    context: SetupContext,
    stmt: VariableStatement,
    pagination: DataSourcePagination | None,
    *,
    source_scripted: bool,
) -> VariableSource:
    """Plan variable source execution while keeping policy in Runtime."""
    source = stmt.source
    if source is None:
        raise task_config_error(code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED, name=stmt.name, source=stmt.source)
    storage = stmt.storage
    if storage is not None:
        guidance = stmt.storage_problem(source_scripted=source_scripted)
        if guidance is not None:
            raise task_config_error(
                code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED,
                source="configured storage pool",
                name=stmt.name,
                guidance=guidance,
                location=DescriptorLocation(EL_VARIABLE, attribute="storage"),
            )
    with located_source_read(stmt.source_tag or EL_VARIABLE, line=stmt.source_line, source=source):
        return VariableSource(_plan_variable_source(context, stmt, source, pagination, storage=storage))


def _plan_variable_source(
    context: SetupContext,
    stmt: VariableStatement,
    source: str,
    pagination: DataSourcePagination | None,
    *,
    storage: str | None,
) -> Iterator[object] | _IterationSelector | _DeferredValues:
    full_pool = storage is not None
    source_format = source_file_format_for(EL_VARIABLE, source)
    separator = stmt.separator or context.default_separator

    conflict = variable_source_conflict(source_format, stmt.distribution, stmt.unique, force_full_pool=full_pool)
    if conflict is not None:
        attribute, guidance = conflict
        raise task_config_error(
            code=IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED,
            source=source,
            name=stmt.name,
            guidance=guidance,
            location=DescriptorLocation(EL_VARIABLE, attribute=attribute),
        )

    weighted = is_weighted_draw(source_format)
    selector = None
    cached_length = None
    if not weighted and (stmt.selector is not None or stmt.iteration_selector is not None):
        if not context.sources.is_database(source):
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
            return _IterationSelector(
                statement=stmt,
                selector=stmt.selector if stmt.selector is not None else stmt.iteration_selector,
                prefix=prefix,
                suffix=suffix,
            )

        assert stmt.selector is not None
        selector = interpolate_variables(context, stmt.selector, prefix, suffix)
        full_pool = full_pool or bool(stmt.is_global_variable)
        cached_length = None if full_pool else context.data_source_len.get(data_source_cache_key(stmt))

    rng = (context.derive_seeded_rng() or Random()) if weighted else None
    request = VariableSourceRequest(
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
        seed=None if weighted else lambda: context.stable_distribution_seed(stmt.full_name),
        rng=rng,
        weight_column=stmt.weight_column,
    )
    data = read_values(context.sources, request, None if storage is not None else pagination)
    if storage is None:
        return _DeferredValues(request, pagination) if data is None else iter(data)
    if data is None:
        raise task_config_error(
            code=IssueCode.TASK_VARIABLE_STORAGE_UNRESOLVABLE_SOURCE,
            name=stmt.name,
            source=source,
            storage=storage,
        )
    return _stored_values(data, storage, pagination, bool(stmt.cyclic))


def _stored_values(
    data: Iterable[object], storage: str, page: DataSourcePagination | None, cyclic: bool
) -> Iterator[object]:
    """Keep the pool fixed across rows. Only the iterator position advances."""
    if storage == _Storage.DATA:
        return repeat([DotableDict(row) if isinstance(row, dict) else row for row in data])
    rows = list(data)
    if storage == _Storage.VALUE:
        return repeat(rows[0] if rows else None)
    positions = count(page.skip if page is not None else 0)
    return (VariableIterator(rows, cyclic, position) for position in positions)


__all__ = ["VariableSource", "VariableSourcePlan", "VariableSourcePlanKind", "plan_variable_source"]
