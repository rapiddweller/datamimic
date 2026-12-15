# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

import copy
import itertools
from collections.abc import Generator, Iterable, Iterator
from random import Random
from typing import TypeVar

from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import PoolSelection
from datamimic_ce.engine.io.contracts import DataSourcePagination
from datamimic_ce.errors import IssueCode, task_config_error
from datamimic_ce.randomness import RandomSource, cumulated_index

T = TypeVar("T")


def select_rows(
    data: Iterable[T], pagination: DataSourcePagination | None, cyclic: bool = False, offset: int = 0
) -> list[T]:
    """Apply one IO-owned page window, including cyclic wrap after an offset."""
    if offset:
        data = list(data)[offset:]
    rows = data
    if pagination is not None:
        if cyclic and isinstance(data, list):
            if not data:
                return []
            size = len(data)
            return [copy.deepcopy(data[i % size]) for i in range(pagination.skip, pagination.skip + pagination.limit)]
        source = itertools.cycle(data) if cyclic else data
        rows = itertools.islice(source, pagination.skip, pagination.skip + pagination.limit)
    return [copy.deepcopy(row) for row in rows] if cyclic else list(rows)


def select_row_iterator(
    data: Iterable[T], pagination: DataSourcePagination | None, cyclic: bool = False
) -> Iterator[T]:
    """Return the selected page as an iterator, repeating only that page when cyclic."""
    if pagination is None:
        return iter(itertools.cycle(data) if cyclic else data)
    source = itertools.cycle(data) if cyclic else data
    selected = itertools.islice(source, pagination.skip, pagination.skip + pagination.limit)
    return itertools.cycle(selected) if cyclic else selected


def unique_values(pool: Iterable[T], rng: RandomSource) -> list[T]:
    """Return distinct pool items in random order."""
    seen: set = set()
    distinct: list[T] = []
    for item in pool:
        key = tuple(sorted(item.items())) if isinstance(item, dict) else item
        if key not in seen:
            seen.add(key)
            distinct.append(item)
    rng.shuffle(distinct)
    return distinct


def unique_value_iter(pool: Iterable[T], rng: RandomSource) -> Generator[T, None, int]:
    """Yield distinct pool items. The generator returns their count, which the caller names when the pool is empty."""
    distinct = unique_values(pool, rng)
    yield from distinct
    return len(distinct)


def get_shuffled_data_with_cyclic(
    data: Iterable[T], pagination: DataSourcePagination | None, cyclic: bool | None, seed: int
) -> list[T]:
    """Return a seeded shuffled window, optionally cycling through the source."""
    pool = list(data)
    source_len = len(pool)
    if source_len == 0:
        return []

    if pagination is None:
        start_idx = 0
        end_idx = source_len
    else:
        start_idx = pagination.skip
        end_idx = pagination.skip + pagination.limit

    if not cyclic:
        end_idx = min(end_idx, source_len)

    current_seed = seed + int(start_idx / source_len)
    res: list[T] = []
    while len(res) <= end_idx - start_idx or len(res) < (start_idx % source_len) + end_idx - start_idx:
        shuffle_data = pool.copy()
        # Seeded synthetic data must replay; this shuffle does not protect secrets.
        Random(current_seed).shuffle(shuffle_data)  # NOSONAR(S2245)
        res.extend(shuffle_data)
        current_seed += 1

    start_idx_cap = start_idx % source_len
    return res[start_idx_cap : start_idx_cap + end_idx - start_idx]


def select_pool(
    data: Iterable[T],
    pagination: DataSourcePagination | None,
    *,
    distribution: SourceDistribution,
    cyclic: bool | None,
    seed: int,
    unique: bool | None,
    label: str,
) -> list[T]:
    """Select a finite page from a seeded pool. Distinctness takes precedence over distribution."""
    if unique:
        return get_unique_data(data, pagination, seed, label)
    if distribution is SourceDistribution.ORDERED:
        return select_rows(data, pagination, cyclic=bool(cyclic))
    if distribution == SourceDistribution.CUMULATED:
        return get_cumulated_data(data, pagination, seed)
    return get_shuffled_data_with_cyclic(data, pagination, cyclic, seed)


def get_unique_data(data: Iterable[T], pagination: DataSourcePagination | None, seed: int, label: str) -> list[T]:
    """Return a seeded, paginated distinct selection; fail if the pool is too small."""
    distinct = unique_values(data, Random(seed))
    if pagination is None:
        return distinct
    end = pagination.skip + pagination.limit
    if end > len(distinct):
        raise ValueError(f"Cannot generate {end} unique values for {label}: only {len(distinct)} distinct available")
    return distinct[pagination.skip : end]


def get_cumulated_data(data: Iterable[T], pagination: DataSourcePagination | None, seed: int) -> list[T]:
    """Return a paginated seeded draw sequence sampled with replacement."""
    rows = list(data)
    source_len = len(rows)
    if source_len == 0:
        return []

    start = pagination.skip if pagination is not None else 0
    size = pagination.limit if pagination is not None else source_len
    rng = Random(seed)
    # Replay the prefix to keep the stream stable, but retain only the requested page.
    for _ in range(start):
        cumulated_index(rng, source_len - 1)
    return [rows[cumulated_index(rng, source_len - 1)] for _ in range(size)]


def select_generate_pool(
    pool: list[dict[str, object]],
    pagination: DataSourcePagination,
    selection: PoolSelection,
    seed: int,
    name: str,
) -> list[dict[str, object]]:
    """Apply one validated generate selection over a worker's absolute row window."""
    if selection.weight_column is not None:
        return get_weighted_data(pool, selection.weight_column, pagination, seed)
    return select_pool(
        pool,
        pagination,
        distribution=selection.distribution,
        cyclic=selection.cyclic,
        seed=seed,
        unique=selection.unique,
        label=f"<generate> '{name}'",
    )


def get_weighted_data(
    pool: list[dict[str, object]], weight_column: str, pagination: DataSourcePagination, seed: int
) -> list[dict[str, object]]:
    """Return a paginated seeded draw sequence sampled with replacement by a weight column, without that column."""
    if not pool:
        raise task_config_error(code=IssueCode.TASK_WEIGHTED_ENTITY_EMPTY)
    if weight_column not in pool[0]:
        raise task_config_error(code=IssueCode.TASK_WEIGHTED_ENTITY_WEIGHT_COLUMN_MISSING, weight_column=weight_column)
    try:
        weights = [float(str(row[weight_column])) for row in pool]
    except (KeyError, TypeError, ValueError) as error:
        raise task_config_error(
            code=IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES, weight_column=weight_column
        ) from error
    total = sum(weights)  # NaN and infinity fail the range test
    if any(weight < 0 for weight in weights) or not 0 < total < float("inf"):
        raise task_config_error(code=IssueCode.TASK_WEIGHTED_ENTITY_NO_WEIGHT_VALUES, weight_column=weight_column)

    start = pagination.skip
    end = start + pagination.limit
    rng = Random(seed)
    picks: list[dict[str, object]] = rng.choices(pool, weights=weights, k=end)[start:]
    drawn: list[dict[str, object]] = []
    for pick in picks:
        row = dict(pick)
        del row[weight_column]
        drawn.append(row)
    return drawn
