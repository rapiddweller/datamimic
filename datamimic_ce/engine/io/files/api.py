# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Read installed domain datasets in their supported shapes."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, TypeGuard

from datamimic_ce.engine.io.files.cache import FileContentStorage as _FileContentStorage
from datamimic_ce.engine.io.files.readers import (
    FileUtil as _FileUtil,
)
from datamimic_ce.engine.io.files.readers import (
    JsonValue,
)
from datamimic_ce.engine.io.files.readers import (
    packaged_dataset_scope as _packaged_dataset_scope,
)

if TYPE_CHECKING:
    from pandas import DataFrame

__all__ = [
    "CsvRecords",
    "CsvRows",
    "HeaderedCsv",
    "JsonValue",
    "WeightedCsvRows",
    "WeightedRecords",
    "WeightedValues",
    "read_csv_records",
    "read_csv_rows",
    "read_headered_csv",
    "read_json",
    "read_weighted_frame",
    "read_weighted_records",
    "read_weighted_rows",
    "read_weighted_values",
]


CsvRows: TypeAlias = list[tuple[str, ...]]
CsvRecords: TypeAlias = list[dict[str, str]]
HeaderedCsv: TypeAlias = tuple[dict[str, int], CsvRows]
WeightedValues: TypeAlias = tuple[list[str], list[float]]
WeightedCsvRows: TypeAlias = tuple[CsvRows, list[float]]
WeightedRecords: TypeAlias = tuple[list[float], CsvRecords]


def _is_headered_csv(value: object) -> TypeGuard[HeaderedCsv]:
    return (
        isinstance(value, tuple)
        and len(value) == 2
        and isinstance(value[0], dict)
        and all(isinstance(key, str) and isinstance(index, int) for key, index in value[0].items())
        and isinstance(value[1], list)
        and all(isinstance(row, tuple) and all(isinstance(cell, str) for cell in row) for row in value[1])
    )


def read_csv_records(path: Path, package_root: Path, separator: str) -> CsvRecords:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_csv_to_dict_list(path, separator)


def read_headered_csv(path: Path, package_root: Path, separator: str, cache_key: str | None = None) -> HeaderedCsv:
    with _packaged_dataset_scope(path, package_root):
        if cache_key is None:
            return _FileUtil.read_csv_to_dict_of_tuples_with_header(path, separator)
        cached = _FileContentStorage.load_file_with_custom_func(
            cache_key,
            lambda: _FileUtil.read_csv_to_dict_of_tuples_with_header(path, separator),
            variant=("headered-csv", separator),
        )
        if _is_headered_csv(cached):
            return cached
        raise ValueError(f"Cached headered CSV at '{path}' has an invalid shape")


def read_csv_rows(path: Path, package_root: Path, separator: str) -> CsvRows:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_csv_to_list_of_tuples_without_header(path, separator)


def read_weighted_values(path: Path, package_root: Path, separator: str) -> WeightedValues:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_wgt_file(path, separator)


def read_weighted_rows(path: Path, package_root: Path, weight_column_index: int, separator: str) -> WeightedCsvRows:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_mutil_column_wgt_file(path, weight_column_index, separator)


def read_weighted_records(path: Path, package_root: Path, weight_column: str, separator: str) -> WeightedRecords:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_csv_having_weight_column(path, weight_column, separator)


def read_weighted_frame(path: Path, package_root: Path, separator: str) -> DataFrame:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_weight_csv(path, separator)


def read_json(path: Path, package_root: Path) -> JsonValue:
    with _packaged_dataset_scope(path, package_root):
        return _FileUtil.read_json(path)
