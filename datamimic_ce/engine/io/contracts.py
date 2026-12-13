"""Typed requests accepted by the IO boundary."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Protocol, TypeAlias, TypedDict

DBUNIT_ROOT = "dataset"


@dataclass(frozen=True)
class OptionalAdapterType:
    """The module and native class names of an optional adapter's type.

    An object carries its own type identity. Reading that identity needs neither an import of the
    optional package nor a probe of the import table, so a value from an absent package is simply
    never classified as one of these types. NumPy exposes the same native type as ``bool`` and
    ``bool_``, so an adapter may name both.
    """

    module: str
    qualified_names: tuple[str, ...]


BSON_OBJECT_ID = OptionalAdapterType("bson.objectid", ("ObjectId",))
MYSQL_ERROR = OptionalAdapterType("mysql.connector.errors", ("Error",))
NUMPY_BOOL = OptionalAdapterType("numpy", ("bool", "bool_"))
ORACLE_ERROR = OptionalAdapterType("oracledb.exceptions", ("Error",))
PYMONGO_ERROR = OptionalAdapterType("pymongo.errors", ("PyMongoError",))
SQLALCHEMY_ERROR = OptionalAdapterType("sqlalchemy.exc", ("SQLAlchemyError",))


def _is_named(candidate: type, adapter: OptionalAdapterType) -> bool:
    return candidate.__module__ == adapter.module and candidate.__qualname__ in adapter.qualified_names


def has_optional_type(value: object, adapter: OptionalAdapterType) -> bool:
    """Whether ``value`` has exactly the native type named by ``adapter``."""
    return _is_named(type(value), adapter)


def derives_from_optional_type(value: object, adapter: OptionalAdapterType) -> bool:
    """Whether ``value`` is the named native type or one of its subclasses."""
    return any(_is_named(candidate, adapter) for candidate in type(value).__mro__)


class Exporter:
    pass


MemstoreRow: TypeAlias = dict[str, object]
"""A mutable stored row with DSL-defined string columns and native cell values."""

ColumnRow: TypeAlias = tuple[object, ...]
"""One database row projected onto the requested columns."""


class ColumnKind(StrEnum):
    """Column type of a table that ``createTable`` creates; the RDBMS client maps each kind to a SQLAlchemy type."""

    TEXT = "text"
    INTEGER = "integer"
    FLOAT = "float"
    DECIMAL = "decimal"
    BOOLEAN = "boolean"
    BINARY = "binary"
    DATE = "date"
    DATETIME = "datetime"


# bool before int and datetime before date: each is a subclass of the type after it.
_VALUE_KINDS: tuple[tuple[type, ColumnKind], ...] = (
    (bool, ColumnKind.BOOLEAN),
    (int, ColumnKind.INTEGER),
    (float, ColumnKind.FLOAT),
    (Decimal, ColumnKind.DECIMAL),
    (datetime, ColumnKind.DATETIME),
    (date, ColumnKind.DATE),
    (str, ColumnKind.TEXT),
)


def column_kind_of_type(python_type: type) -> ColumnKind | None:
    """The column kind of a Python value type; None for a type no kind covers (NoneType included)."""
    return next((kind for covered, kind in _VALUE_KINDS if issubclass(python_type, covered)), None)


# The value kinds a column of each kind holds without a loss or an error: an integer fits a float column, a float does
# not fit an integer column, and text does not fit a numeric column. A text column holds numbers, booleans and dates
# as text (drivers write ISO text), the common pattern for ids and codes on a hand-written table.
_ACCEPTED_KINDS: dict[ColumnKind, frozenset[ColumnKind]] = {
    ColumnKind.TEXT: frozenset(
        {
            ColumnKind.TEXT,
            ColumnKind.INTEGER,
            ColumnKind.FLOAT,
            ColumnKind.DECIMAL,
            ColumnKind.BOOLEAN,
            ColumnKind.DATE,
            ColumnKind.DATETIME,
        }
    ),
    ColumnKind.INTEGER: frozenset({ColumnKind.INTEGER, ColumnKind.BOOLEAN}),
    ColumnKind.FLOAT: frozenset({ColumnKind.FLOAT, ColumnKind.INTEGER}),
    ColumnKind.DECIMAL: frozenset({ColumnKind.DECIMAL, ColumnKind.FLOAT, ColumnKind.INTEGER}),
    ColumnKind.BOOLEAN: frozenset({ColumnKind.BOOLEAN}),
    ColumnKind.BINARY: frozenset({ColumnKind.BINARY}),
    ColumnKind.DATE: frozenset({ColumnKind.DATE}),
    ColumnKind.DATETIME: frozenset({ColumnKind.DATETIME, ColumnKind.DATE}),
}


def column_accepts(column: ColumnKind, value: ColumnKind) -> bool:
    """Whether a column of kind ``column`` holds a value of kind ``value`` without a loss or an error."""
    return value in _ACCEPTED_KINDS[column]


class ExportMetadata(TypedDict, total=False):
    target_entity: str
    selector: str
    type: str


class EntityValue(ABC):
    @abstractmethod
    def to_dict(self) -> Mapping[str, object]: ...


class DataSourcePagination:
    """Page window for source reads."""

    def __init__(self, skip: int, limit: int):
        self._skip = skip
        self._limit = limit

    @property
    def skip(self) -> int:
        return self._skip

    @property
    def limit(self) -> int:
        return self._limit


class MemstoreSource(Protocol):
    """The read-only memstore surface consumed by data-source routing.

    A returned row list is live at the time of the read. A write or reconciliation may replace
    the stored list.
    """

    def get_all_data_by_type(self, product_type: str) -> list[MemstoreRow]: ...

    def get_data_by_type(self, product_type: str | None) -> list[MemstoreRow]: ...

    def get_data_len_by_type(self, entity_name: str | None) -> int: ...


class RandomRowsByColumnsClient(Protocol):
    """Client capability used by memstore reconciliation against a referenced table."""

    def get_random_rows_by_columns(self, table_name: str, column_names: list[str], /) -> list[ColumnRow]: ...


class SqlScriptClient(Protocol):
    """Client capability required to execute a SQL script."""

    def execute_sql_script(self, query: str, /) -> None: ...


@dataclass(frozen=True)
class SmokeExportRequest:
    descriptor_dir: Path
    task_id: str
    basename: str
    full_name: str
    rows: list[dict[str, object]]
    exporter_name: str
    params: dict[str, object]
    default_separator: str
    default_line_separator: str


__all__ = [
    "ColumnKind",
    "ColumnRow",
    "column_accepts",
    "column_kind_of_type",
    "Exporter",
    "DataSourcePagination",
    "EntityValue",
    "ExecutedExport",
    "ExportMetadata",
    "MemstoreRow",
    "MemstoreSource",
    "RandomRowsByColumnsClient",
    "SqlScriptClient",
    "SmokeExportRequest",
]


@dataclass(frozen=True)
class ExecutedExport:
    """Identity of output shared by the workers contributing to its completion."""

    product_name: str
    export_uri: str | None
    targets: tuple[str, ...]
