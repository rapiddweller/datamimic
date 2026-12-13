"""Generated rows and the actual nested export executions for one worker/page."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from datamimic_ce.engine.dsl.api import GenerateStatement
from datamimic_ce.engine.io.api import ExportSettings
from datamimic_ce.engine.io.contracts import ExecutedExport
from datamimic_ce.errors import IssueCode, task_config_error


@dataclass(frozen=True)
class GenerationPlan:
    """One invocation shared by the worker context and separately serialized generator cache."""

    count: int
    workers: int
    nested_key: bool = False
    invocation_id: UUID = field(default_factory=uuid4)
    export_settings: ExportSettings | None = None


@dataclass
class TotalRowBudget:
    """One runtime run's shared allowance for captured product rows."""

    limit: int
    used: int = 0

    def reserve(self) -> None:
        if self.used >= self.limit:
            raise task_config_error(code=IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED, limit=self.limit)
        self.used += 1

    def release(self, rows: int) -> None:
        self.used -= rows


@dataclass
class NestedExport:
    statement: GenerateStatement
    export: ExecutedExport
    rows: list[dict[str, object]]
    children: list[NestedExport] = field(default_factory=list)


class GenerationResult(dict[str, list[dict[str, object]]]):
    """Keep public product names while transporting execution metadata across workers."""

    def __init__(self) -> None:
        super().__init__()
        self.exports: dict[ExecutedExport, set[int]] = {}
        self.nested_exports: list[NestedExport] = []
        # The ordinal is local to the outer generate's statement tree. It is
        # identical in each worker copy and distinguishes same-named branches.
        self.memstore_rows: dict[int, list[dict[str, object]]] = {}
        self.produced_rows = 0

    def extend_rows(self, products: Mapping[str, list[dict[str, object]]]) -> None:
        """Own each product list and keep the original rows in arrival order."""
        for name, rows in products.items():
            self.setdefault(name, []).extend(rows)

    def record_export(self, export: ExecutedExport, worker_id: int) -> None:
        self.exports.setdefault(export, set()).add(worker_id)

    def merge_exports(self, result: dict[str, list]) -> None:
        if isinstance(result, GenerationResult):
            for export, workers in result.exports.items():
                self.exports.setdefault(export, set()).update(workers)

    def collect_memstore_rows(self, export: NestedExport, slots: dict[GenerateStatement, int]) -> None:
        slot = slots.get(export.statement)
        if slot is not None:
            self.memstore_rows.setdefault(slot, []).extend(export.rows)
        for child in export.children:
            self.collect_memstore_rows(child, slots)

    def record_page(self, rows: list[dict[str, object]]) -> int:
        """Count the producer's rows even when the caller does not retain the page."""
        count = len(rows)
        self.produced_rows += count
        return count

    def merge_worker(self, result: GenerationResult) -> None:
        self.merge_exports(result)
        for slot, rows in result.memstore_rows.items():
            self.memstore_rows.setdefault(slot, []).extend(rows)
        self.produced_rows += result.produced_rows
        self.extend_rows(result)
