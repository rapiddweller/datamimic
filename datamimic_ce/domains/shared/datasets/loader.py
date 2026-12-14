from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias, TypeGuard

from datamimic_ce.domains.domain_core.datasets.path import dataset_path, packaged_domain_data_root
from datamimic_ce.engine.io.files.api import (
    CsvRecords,
    CsvRows,
    HeaderedCsv,
    JsonValue,
    WeightedCsvRows,
    WeightedRecords,
    WeightedValues,
)
from datamimic_ce.engine.io.files.api import (
    read_csv_records as read_packaged_csv_records,
)
from datamimic_ce.engine.io.files.api import (
    read_csv_rows as read_packaged_csv_rows,
)
from datamimic_ce.engine.io.files.api import (
    read_headered_csv as read_packaged_headered_csv,
)
from datamimic_ce.engine.io.files.api import (
    read_json as read_packaged_json,
)
from datamimic_ce.engine.io.files.api import (
    read_weighted_frame as read_packaged_weighted_frame,
)
from datamimic_ce.engine.io.files.api import (
    read_weighted_records as read_packaged_weighted_records,
)
from datamimic_ce.engine.io.files.api import (
    read_weighted_rows as read_packaged_weighted_rows,
)
from datamimic_ce.engine.io.files.api import (
    read_weighted_values as read_packaged_weighted_values,
)

if TYPE_CHECKING:
    from pandas import DataFrame

JsonObject: TypeAlias = dict[str, JsonValue]
JsonData: TypeAlias = list[JsonObject] | JsonObject
CITY_STATE_COLUMN = "state.id"


def _is_json_records(value: JsonValue) -> TypeGuard[list[JsonObject]]:
    return isinstance(value, list) and all(isinstance(row, dict) for row in value)


"""
Lightweight helpers to load weighted datasets and pick values consistently.

WHY: Many generators do the same: load a (value, weight) CSV and perform a
weighted pick, sometimes sampling multiple without replacement. Centralize
the tiny bits to keep domain generators clean and consistent.
"""


def pick_one_weighted(rng: random.Random, values: Sequence[str], weights: Sequence[float]) -> str:
    return rng.choices(values, weights=weights, k=1)[0]


def pick_weighted_from_headered_csv(
    rng: random.Random, file_path: Path, *, value_col: str, weight_col: str = "weight"
) -> str:
    """Pick one value (by weight) from a headered CSV's named value column.

    For CSVs that carry a header row and more than the bare ``value,weight`` shape
    that :func:`load_weighted_values` expects. Raises if a required column is absent.
    """
    header, rows = read_headered_csv(file_path)
    w_idx = header.get(weight_col)
    v_idx = header.get(value_col)
    if w_idx is None or v_idx is None:
        raise ValueError(
            f"{file_path} is missing required column(s): "
            f"value_col={value_col!r}, weight_col={weight_col!r} (header columns: {sorted(header)})"
        )
    choice = rng.choices(rows, weights=[float(r[w_idx]) for r in rows], k=1)[0]
    return choice[v_idx]


def sample_weighted_no_replacement(
    rng: random.Random, values: Sequence[str], weights: Sequence[float], k: int
) -> list[str]:
    pool = list(values)
    pool_w = list(weights)
    picks: list[str] = []
    for _ in range(min(k, len(pool))):
        # Equal labels can have different weights. Remove the exact row drawn.
        idx = rng.choices(range(len(pool)), weights=pool_w, k=1)[0]
        picks.append(pool.pop(idx))
        del pool_w[idx]
    return picks


def load_weighted_values_try_dataset(
    *relative: str | Path, dataset: str | None, start: Path
) -> tuple[Sequence[str], Sequence[float]]:
    """Load weighted values from a dataset-suffixed CSV.

    Example: ("healthcare", "hospital", "name_patterns.csv", dataset="US")
    resolves "name_patterns_US.csv".
    """
    parts = [str(p) for p in relative]
    if not parts:
        raise ValueError("relative path must include a filename")

    filename = parts[-1]
    base_parts = parts[:-1]
    base_path = dataset_path(*base_parts, filename, start=start)

    # No dataset provided: treat as global file and load directly
    if not dataset:
        return read_weighted_values(base_path)

    # Always resolve through dataset_path() so we get consistent behavior:
    # - strict mode: no fallback, missing file will surface at read time
    # - non-strict: attempt _US fallback with a single warning per dataset
    normalized = dataset.upper()
    stem = Path(filename).stem
    suffix = Path(filename).suffix or ""
    suffixed = f"{stem}_{normalized}{suffix}"
    ds_path = dataset_path(*base_parts, suffixed, start=start)
    return read_weighted_values(ds_path)


def read_csv_records(file_path: Path, separator: str = ",") -> CsvRecords:
    return read_packaged_csv_records(file_path, packaged_domain_data_root(), separator)


def read_headered_csv(file_path: Path, delimiter: str = ",") -> HeaderedCsv:
    return read_packaged_headered_csv(file_path, packaged_domain_data_root(), delimiter)


def read_csv_rows(file_path: Path, delimiter: str = ",") -> CsvRows:
    return read_packaged_csv_rows(file_path, packaged_domain_data_root(), delimiter)


def read_weighted_values(file_path: Path, delimiter: str = ",") -> WeightedValues:
    return read_packaged_weighted_values(file_path, packaged_domain_data_root(), delimiter)


def read_multi_column_weighted_values(
    file_path: Path, weight_col_index: int = 1, delimiter: str = ","
) -> WeightedCsvRows:
    return read_packaged_weighted_rows(file_path, packaged_domain_data_root(), weight_col_index, delimiter)


def read_weighted_records(file_path: Path, weight_column: str, delimiter: str = ",") -> WeightedRecords:
    return read_packaged_weighted_records(file_path, packaged_domain_data_root(), weight_column, delimiter)


def read_weighted_dataframe(file_path: Path, separator: str = ",") -> DataFrame:
    return read_packaged_weighted_frame(file_path, packaged_domain_data_root(), separator)


def read_json_data(file_path: Path) -> JsonData:
    value = read_packaged_json(file_path, packaged_domain_data_root())
    if isinstance(value, dict):
        return value
    if _is_json_records(value):
        return value
    raise ValueError(f"JSON dataset '{file_path}' must contain an object or a list of objects")


def read_cached_headered_csv(file_path: Path, cache_key: str) -> HeaderedCsv:
    return read_packaged_headered_csv(file_path, packaged_domain_data_root(), ",", cache_key)
