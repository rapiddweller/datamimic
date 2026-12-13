"""Typed inputs and outputs for a runtime descriptor execution."""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass, field
from pathlib import Path
from typing import Protocol, TypeAlias

from datamimic_ce.engine.dsl.api import (
    ATTR_COUNT,
    ATTR_WHERE,
    EL_GENERATE,
    ConnectionProfileLoader,
    GenerateStatement,
    SetupStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.errors import DescriptorLocation, IssueCode, task_config_error


class FactoryConfig:
    """Configuration for generating a selected entity through the runtime."""

    def __init__(self, entity_name: str, count: int, custom_data: dict[str, object] | None = None):
        self._entity_name = entity_name
        self._count = count
        self._custom_data = custom_data

    @property
    def entity_name(self) -> str:
        return self._entity_name

    @property
    def count(self) -> int:
        return self._count

    @property
    def custom_data(self) -> dict[str, object] | None:
        return self._custom_data


StatementTransformer = Callable[[SetupStatement], None]


@dataclass
class BoundedGeneration:
    """One declaration's per-invocation limit, original DDL clients and accumulated execution evidence."""

    limit: int
    table_clients: tuple[tuple[str, Dbms, str | None], ...] = ()
    resolved_rows: int = 0
    nested_list_ended_early: bool = False
    planned_tables: list[tuple[str, str, str]] = field(default_factory=list)
    use_limit: bool = False
    file_rows: int | None = None

    def count_override(self, measured: int | None, *, file_source: bool, declared: bool) -> int | None:
        if file_source:
            self.file_rows = measured
        if not self.use_limit:
            return None
        # A source-sized file keeps its own length even for cyclic or replacement draws.
        if not declared and self.file_rows is not None:
            return min(self.limit, self.file_rows)
        return self.limit

    def record_count(self, count: int, *, kept_rows: bool = False) -> None:
        """Only accepted counts contribute to the total that Build compares with captured rows."""
        if count > self.limit:
            raise task_config_error(
                code=IssueCode.TASK_COUNT_ABOVE_BOUNDED_LIMIT,
                count=count,
                limit=self.limit,
                location=DescriptorLocation(EL_GENERATE, attribute=ATTR_WHERE if kept_rows else ATTR_COUNT),
                kept_rows=count if kept_rows else None,
            )
        self.resolved_rows += count

    def record_nested_underrun(self) -> None:
        """One short list invalidates completeness even if later parents supply full lists."""
        self.nested_list_ended_early = True


BoundedGenerations: TypeAlias = Mapping[GenerateStatement, BoundedGeneration]


@dataclass(frozen=True)
class RunRequest:
    descriptor_path: Path
    task_id: str | None = None
    platform_props: dict[str, str] | dict[str, object] | None = None
    _: KW_ONLY
    test_mode: bool = False
    factory_config: FactoryConfig | None = None
    log_level: int = logging.INFO
    statement_transformer: StatementTransformer | None = None
    profile_loader: ConnectionProfileLoader | None = None
    included_statement_transformer: StatementTransformer | None = None
    total_row_limit: int | None = None
    bounded_generations: BoundedGenerations | None = None

    def __post_init__(self) -> None:
        if self.total_row_limit is not None and (type(self.total_row_limit) is not int or self.total_row_limit < 1):
            raise ValueError("total_row_limit must be positive")


@dataclass(frozen=True)
class RunResult:
    captured: dict[str, list[object]] | None


class RunSession(Protocol):
    """Runtime-owned lifecycle for a single descriptor execution."""

    def execute(self) -> RunResult: ...

    def capture_test_result(self) -> dict[str, list[object]] | None: ...

    def memstore_rows(self, memstore_id: str, entity: str) -> Sequence[object] | None:
        """The rows one memstore holds for one entity now; None when the run declares no such memstore."""
