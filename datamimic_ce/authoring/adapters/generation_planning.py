# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Plan per-product capture bounds and reconcile them with execution evidence."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace

from datamimic_ce.authoring.adapters.bounded_execution_policy import BoundedPolicyRefusal
from datamimic_ce.authoring.adapters.worker_messages import (
    CapturedRows,
    CountBoundaryKind,
    MemstoreBindingStatus,
    MemstoreProducer,
    MemstoreSourceBinding,
    ProductBudget,
)
from datamimic_ce.engine.dsl.api import GenerateStatement, SetupStatement, iter_generate_statements
from datamimic_ce.engine.dsl.targets import resolve_memstore_target
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.dsl.vocabulary.product_identity import capture_product_name
from datamimic_ce.engine.runtime.contracts import BoundedGeneration
from datamimic_ce.errors import get_descriptor_name

_ProducerIndex = dict[tuple[str, str], list[MemstoreProducer]]

_UNDERRUN_REASON = (
    "the captured rows differ from the count that the run resolved from where=, a count expression or a count range;"
    " a non-cyclic variable source or a generator ended early"
)
_NESTED_LIST_UNDERRUN_REASON = (
    "a <nestedKey> list ended before its count: a non-cyclic variable source or a generator ended early"
)


def _memstore_producers(
    root_stmt: SetupStatement,
    memstore_ids: set[str],
) -> tuple[MemstoreProducer, ...]:
    producers: list[MemstoreProducer] = []
    for statement in iter_generate_statements(root_stmt):
        entity = statement.export_declaration.memstore_entity
        source_id = resolve_memstore_target(statement.targets, memstore_ids.__contains__)
        if source_id is not None:
            producers.append(
                MemstoreProducer(
                    source_id=source_id,
                    entity=entity,
                    product=capture_product_name(statement.full_name),
                )
            )
    return tuple(producers)


def _index(producers: tuple[MemstoreProducer, ...]) -> _ProducerIndex:
    index: _ProducerIndex = {}
    for producer in producers:
        index.setdefault((producer.source_id, producer.entity), []).append(producer)
    return index


@dataclass(frozen=True)
class _GenerationStep:
    """A step sees the run-wide producer index but owns its own set of capture names."""

    memstores: set[str]
    producers: _ProducerIndex
    unresolved_includes: bool
    seen: set[str] = field(default_factory=set, init=False)

    def source_for(self, stmt: GenerateStatement) -> MemstoreSourceBinding | None:
        if stmt.source is None or stmt.source not in self.memstores:
            return None
        entity = stmt.memstore_source_entity
        if entity is None:
            return None
        candidates = tuple(self.producers.get((stmt.source, entity), ()))
        if self.unresolved_includes:
            status = MemstoreBindingStatus.UNRESOLVED_INCLUDES
            candidates = ()
        elif len(candidates) == 1:
            status = MemstoreBindingStatus.RESOLVED
        elif candidates:
            status = MemstoreBindingStatus.AMBIGUOUS
        else:
            status = MemstoreBindingStatus.MISSING
        return MemstoreSourceBinding(
            source_id=stmt.source,
            entity=entity,
            status=status,
            producers=candidates,
        )


def _product_budget(
    stmt: GenerateStatement, parent_name: str | None, max_count: int, memstore_source: MemstoreSourceBinding | None
) -> ProductBudget:
    declaration = stmt.declared_count
    requested = None
    if isinstance(declaration, int):
        requested = declaration
        count_kind = CountBoundaryKind.STATIC
        bounded_without_cap = requested <= max_count
        reason = (
            f"static count {requested} is within the per-invocation limit"
            if bounded_without_cap
            else f"static count {requested} exceeds per-invocation limit {max_count}"
        )
    elif isinstance(declaration, str):
        count_kind = CountBoundaryKind.DYNAMIC
        if stmt.source is None:
            # The expression is evaluated per invocation and the runtime guard refuses a value above
            # max_count; check_runtime_counts compares the capture with the evaluated total.
            bounded_without_cap = True
            reason = "dynamic count was evaluated at runtime within the per-invocation limit"
        else:
            # A source may end before the evaluated count, so only the replaced count is provable.
            bounded_without_cap = False
            reason = "dynamic count was replaced by the per-invocation limit"
    elif isinstance(declaration, tuple):
        _, range_bound = declaration
        count_kind = CountBoundaryKind.RANGE
        bounded_without_cap = range_bound <= max_count
        reason = (
            f"count range has static upper bound {range_bound}"
            if bounded_without_cap
            else f"count range can exceed per-invocation limit {max_count}"
        )
    elif stmt.where is not None:
        # Only the run counts kept rows and refuses more than max_count; check_runtime_counts compares them.
        count_kind = CountBoundaryKind.DYNAMIC
        bounded_without_cap = True
        reason = "file source rows kept by where= were counted at runtime within the per-invocation limit"
    else:
        # The run can lower this provisional cap to the measured file length. Never query a
        # live client here or infer its size from the number of captured rows.
        count_kind = CountBoundaryKind.SOURCE
        bounded_without_cap = False
        reason = (
            "runtime cardinality is not statically known; give the generate a literal count, a count "
            "expression over the rows it produces, minCount/maxCount, or a finite source"
            if stmt.source is None
            else "runtime cardinality is not statically known"
        )

    return ProductBudget(
        name=capture_product_name(stmt.full_name),
        parent_name=parent_name,
        requested_per_parent=requested,
        explicit_count=requested is not None,
        count_kind=count_kind,
        source_rows_per_parent=None,
        source_exhaustible=stmt.source_exhaustible,
        memstore_source=memstore_source,
        source_offset=stmt.offset,
        cyclic=bool(stmt.cyclic),
        output_multiplier=stmt.rows_per_count,
        bounded_without_cap=bounded_without_cap,
        cap_applied=not bounded_without_cap,
        reason=reason,
    )


@dataclass
class CapturePlan:
    """Keep one current generation per product across the entry and all included steps."""

    max_count: int
    allow_side_effects: bool
    skipped: list[str] = field(default_factory=list, init=False)
    executed: list[str] = field(default_factory=list, init=False)
    budgets: dict[str, ProductBudget] = field(default_factory=dict, init=False)
    _statements: dict[str, GenerateStatement] = field(default_factory=dict, init=False)
    generations: dict[GenerateStatement, BoundedGeneration] = field(default_factory=dict, init=False)
    _origins: dict[str, tuple[str | None, int | None]] = field(default_factory=dict, init=False)

    _writers: dict[str, MemstoreProducer] = field(default_factory=dict, init=False)
    _graph: _ProducerIndex | None = None

    @classmethod
    def for_run(
        cls, max_count: int, *, allow_side_effects: bool, producers: tuple[MemstoreProducer, ...] | None
    ) -> CapturePlan:
        """An inspected graph with no writers is different from an unresolved graph."""
        return cls(max_count, allow_side_effects, _graph=None if producers is None else _index(producers))

    def begin_step(self, root: SetupStatement, memstores: set[str], *, has_included_stores: bool) -> _GenerationStep:
        """Resolve this step's concrete writers before restricting targets. Readers can span steps."""
        writers = _memstore_producers(root, memstores)
        self._writers.update((writer.product, writer) for writer in writers)
        return _GenerationStep(
            memstores,
            self._graph if self._graph is not None else _index(writers),
            unresolved_includes=has_included_stores and self._graph is None,
        )

    @property
    def planned_tables(self) -> tuple[tuple[str, str, str], ...]:
        return tuple(table for stmt in self._statements.values() for table in self.generations[stmt].planned_tables)

    def register(
        self,
        stmt: GenerateStatement,
        *,
        step: _GenerationStep,
        parent_name: str | None,
        table_clients: tuple[tuple[str, Dbms, str | None], ...],
    ) -> None:
        budget = _product_budget(stmt, parent_name, self.max_count, step.source_for(stmt))
        name = budget.name
        origin = (get_descriptor_name(), stmt.source_line)
        if name in step.seen or self._origins.get(name, origin) != origin:
            raise BoundedPolicyRefusal("Included products require distinct canonical capture identities")
        step.seen.add(name)
        self._origins[name] = origin
        self.generations[stmt] = BoundedGeneration(
            limit=self.max_count, table_clients=table_clients, use_limit=budget.cap_applied
        )
        if name in self._statements:
            self.generations.pop(self._statements[name])
            # Exporter rows combine invocations. Without per-invocation observations, neither
            # requested cardinality nor source exhaustion can be attributed safely.
            budget = replace(
                budget,
                requested_per_parent=None,
                explicit_count=False,
                source_rows_per_parent=None,
                source_exhaustible=False,
                memstore_source=None,
                bounded_without_cap=False,
                cap_applied=False,
                reason="repeated include invocations have aggregated capture",
            )
        self._statements[name] = stmt
        self.budgets[name] = budget

    def check_runtime_counts(self, captured: CapturedRows) -> None:
        """A bound without a requested count (where=, a count expression, a range) proves a complete capture only when
        the capture holds every row that the run resolved: a non-cyclic variable source or a generator that ends early
        stops the rows without an error (GenerateWorker). A requested count is compared in _capture_evidence."""
        for name, stmt in self._statements.items():
            budget = self.budgets[name]
            observed = len(captured[name]) if name in captured else 0
            generation = self.generations[stmt]
            # Repeated includes have an aggregate capture and no attributable invocation budget.
            rows = generation.file_rows
            if rows is not None and (budget.cap_applied or budget.bounded_without_cap):
                budget = replace(budget, source_rows_per_parent=rows)
                if budget.count_kind is CountBoundaryKind.SOURCE:
                    capped = rows > generation.limit
                    budget = replace(
                        budget,
                        requested_per_parent=rows,
                        bounded_without_cap=not capped,
                        cap_applied=capped,
                        reason=(
                            f"file source has {rows} rows, above limit {generation.limit}"
                            if capped
                            else f"file source has {rows} rows at runtime"
                        ),
                    )
                self.budgets[name] = budget
            if generation.nested_list_ended_early:
                # Every row is there, but a list in a row is short: neither a bound nor an exhausted source proves it.
                self.budgets[name] = replace(
                    budget, bounded_without_cap=False, source_exhaustible=False, reason=_NESTED_LIST_UNDERRUN_REASON
                )
            elif (
                budget.bounded_without_cap
                and budget.requested_per_parent is None
                and observed != generation.resolved_rows
            ):
                self.budgets[name] = replace(budget, bounded_without_cap=False, reason=_UNDERRUN_REASON)

    def check_memstore_rows(
        self,
        captured: dict[str, list[object]],
        memstore_rows: Callable[[str, str], Sequence[object] | None],
    ) -> None:
        """A script can change the selected store after delivery. A different store cannot prove its contents."""
        for name, writer in self._writers.items():
            if name not in self.budgets:
                continue
            store, entity = writer.source_id, writer.entity
            rows = memstore_rows(store, entity)
            if rows is not None and captured.get(name, []) != rows:
                self.budgets[name] = replace(
                    self.budgets[name],
                    bounded_without_cap=False,
                    source_exhaustible=False,
                    reason=(
                        f"a script changed memstore '{store}': it does not hold the captured rows of entity '{entity}'"
                    ),
                )
