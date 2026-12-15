# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Schema inference and drift checks for a createTable export."""

from datamimic_ce.engine.dsl.targets import TableDeclaration
from datamimic_ce.engine.dsl.vocabulary.constants.data_type_constants import (
    DATA_TYPE_BINARY,
    DATA_TYPE_BOOL,
    DATA_TYPE_DECIMAL,
    DATA_TYPE_FLOAT,
    DATA_TYPE_INT,
    DATA_TYPE_STRING,
)
from datamimic_ce.engine.io.contracts import ColumnKind, column_accepts, column_kind_of_type
from datamimic_ce.errors import IssueCode, operation_error

_KEY_TYPE_KINDS = {
    DATA_TYPE_STRING: ColumnKind.TEXT,
    DATA_TYPE_INT: ColumnKind.INTEGER,
    DATA_TYPE_FLOAT: ColumnKind.FLOAT,
    DATA_TYPE_DECIMAL: ColumnKind.DECIMAL,
    DATA_TYPE_BOOL: ColumnKind.BOOLEAN,
    DATA_TYPE_BINARY: ColumnKind.BINARY,
}


def infer_table_columns(table: TableDeclaration, rows: list[dict[str, object]]) -> tuple[tuple[str, ColumnKind], ...]:
    """The createTable columns: each field of the first written rows in first-seen order, typed by its key's type=,
    else by its non-null values. Fails with I984 when a column has no type or mixed types, or a primary-key field is
    missing."""
    declared = {name: _KEY_TYPE_KINDS[kind] for name, kind in table.typed_keys}
    columns: dict[str, ColumnKind] = {}
    reason = None
    for name in (field for row in rows for field in row):
        if name in columns:
            continue
        kind = declared.get(name)
        if kind is None:
            values = [row[name] for row in rows if row.get(name) is not None]
            kinds = {column_kind_of_type(type(value)) for value in values}
            if len(kinds) > 1:
                reason = f"column '{name}' holds values of more than one type in the first written rows"
                break
            kind = next(iter(kinds), None)
            if kind is None:
                held = f"a {type(values[0]).__name__} value" if values else "only null values"
                reason = f"column '{name}' holds {held} in the first written rows, so its type is unknown"
                break
        columns[name] = kind
    missing = [name for name in table.primary_key if name not in columns]
    if reason is None and missing:
        reason = f"the primary-key column(s) {', '.join(missing)} are not in the written rows"
    if reason is not None:
        raise operation_error(
            code=IssueCode.OPERATION_CREATE_TABLE_INVALID,
            target=table.name,
            reason=reason,
            migration="set type= (string, int, float, decimal, bool or binary) on the <key> of that column, and "
            "write each primary-key column in every row",
        )
    return tuple(columns.items())


def check_table_columns(target: str, table_columns: dict[str, ColumnKind], rows: list[dict[str, object]]) -> None:
    """Fail with OPERATION_TABLE_DRIFT when a later page writes a field that the first page did not write, or a
    value its column cannot hold: only the first page's fields and types were checked against the table (created
    or existing), so the later field or type is unproven. The message names no row value."""
    extra = sorted({field for row in rows for field in row} - table_columns.keys())
    if extra:
        raise operation_error(
            code=IssueCode.OPERATION_TABLE_DRIFT,
            target=target,
            difference=f"a later page writes the field(s) {', '.join(extra)}, which the first page did not write; "
            "createTable checks the table against the first page only, whether it created the table or found it, "
            "so write each field in the first page, for example with a default value",
        )
    for row in rows:
        for name, value in row.items():
            kind = None if value is None else column_kind_of_type(type(value))
            if kind is not None and not column_accepts(table_columns[name], kind):
                raise operation_error(
                    code=IssueCode.OPERATION_TABLE_DRIFT,
                    target=target,
                    difference=f"a later page writes a {kind.value} value to column {name}, which the first page "
                    f"wrote as {table_columns[name].value}; createTable checks the column type against the "
                    "first page only, so give the <key> a type= or make every page write the same type",
                )
