"""Scalar requests for IO-owned source operations."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from datamimic_ce.engine.dsl.statements.generation.targets import EffectiveTargets
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.randomness import RandomSource

# A where= condition over one file-source row; the runtime builds it, so IO does not import the runtime.
RowPredicate = Callable[[Mapping[str, object]], bool]
RenderedSelector = Callable[[], str | None]


@dataclass(frozen=True)
class GenerateSourceRequest:
    source: str
    descriptor_dir: Path
    name: str
    source_entity: str | None
    source_type: str | None
    separator: str
    where: RowPredicate | None
    columns: tuple[str, ...] | None
    page: DataSourcePagination | None
    offset: int
    cyclic: bool | None
    selector: RenderedSelector | None
    targets: EffectiveTargets
    diagnostic_name: str | None = None


@dataclass(frozen=True)
class GenerateSourceRows:
    rows: list[dict[str, object]]
    file_format: SourceFileFormat | None = None


@dataclass(frozen=True)
class NestedSourceRequest:
    expression: str
    source: str
    descriptor_dir: Path
    source_type: str | None
    source_entity: str | None
    name: str | None
    separator: str | None
    default_separator: str
    cyclic: bool | None


@dataclass(frozen=True)
class ReferenceSourceRequest:
    source: str
    source_type: str
    keys: list[str]
    target_fields: list[str]
    name: str | None
    page: DataSourcePagination | None
    distribution: SourceDistribution | None
    cyclic: bool | None
    unique: bool | None
    seed: int | Callable[[], int]
    rng: RandomSource | Callable[[], RandomSource] | None


@dataclass(frozen=True)
class NamedQuery:
    source: str
    query: str


@dataclass(frozen=True)
class NamedTable:
    source: str
    table: str


RowRead = GenerateSourceRequest | NamedQuery


@dataclass(frozen=True)
class CountSourceRequest:
    source: str
    diagnostic_name: str
    descriptor_dir: Path
    element: str
    source_type: str | None
    source_entity: str | None
    name: str
    separator: str | None
    default_separator: str
    selector: str | RenderedSelector | None
    iteration_selector: str | RenderedSelector | None
    where: RowPredicate | None = None
    columns: tuple[str, ...] | None = None
    blank_selector_attribute: str | None = None
    source_scripted: bool = False
    require_selector_count: bool = False
    weight_column: str | None = None


@dataclass(frozen=True)
class VariableSourceRequest:
    source: str
    descriptor_dir: Path
    separator: str
    source_entity: str | None
    source_type: str | None
    name: str
    materialize_full_pool: bool
    cyclic: bool

    selector: str | None = None
    known_length: int | None = None
    distribution: SourceDistribution = SourceDistribution.ORDERED
    unique: bool = False
    seed: int | Callable[[], int] | None = None
    rng: RandomSource | None = None
    weight_column: str | None = None


CountRead = CountSourceRequest | NamedTable
