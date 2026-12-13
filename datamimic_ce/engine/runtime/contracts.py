"""Typed inputs and outputs for a runtime descriptor execution."""

import logging
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Protocol, TypeAlias

from pydantic import ConfigDict, Field, RootModel, StrictFloat, StrictInt, with_config
from typing_extensions import TypedDict

from datamimic_ce.engine.dsl.api import ConnectionProfileLoader, GenerateStatement, SetupStatement
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms


@with_config(ConfigDict(extra="allow"))
class _PlatformSettings(TypedDict, total=False):
    # The logger formats the limit as a float. Other platform keys belong to the host.
    memory_limit_mb: Annotated[StrictInt | StrictFloat, Field(ge=0, le=sys.float_info.max)] | None


class PlatformConfiguration(RootModel[_PlatformSettings]):
    """Runtime configuration values supplied by a transport."""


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


def generation_count_bounds(min_count: int | None, max_count: int | None) -> tuple[int, int] | None:
    """Return the inclusive bounds used by generate and nestedKey without drawing a count."""
    span = 5
    if min_count is None:
        return None if max_count is None else (max(0, max_count - span), max_count)
    return min_count, min_count + span if max_count is None else max_count


@dataclass
class BoundedGeneration:
    """One declaration's per-invocation limit, original DDL clients and accumulated execution evidence."""

    limit: int
    table_clients: tuple[tuple[str, Dbms, str | None], ...] = ()
    resolved_rows: int = 0
    nested_list_ended_early: bool = False
    planned_tables: list[tuple[str, str, str]] = field(default_factory=list)


BoundedGenerations: TypeAlias = Mapping[GenerateStatement, BoundedGeneration]


@dataclass(frozen=True)
class RunRequest:
    descriptor_path: Path
    task_id: str | None = None
    platform_props: dict[str, str] | dict[str, object] | None = None
    platform_configs: PlatformConfiguration | None = None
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
