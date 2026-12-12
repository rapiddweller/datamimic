# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from copy import deepcopy
from itertools import islice
from random import Random

from datamimic_ce.engine.dsl.api import (
    GenerateStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format,
)
from datamimic_ce.engine.io.api import DataSourcePagination, get_distributed_data, get_unique_data, select_row_iterator
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.sources.generate import load_generate_source
from datamimic_ce.errors import IssueCode, task_config_error


class ChunkSourceReader:
    """Adapt a GenerateStatement source into stable per-page chunk rows."""

    def __init__(
        self,
        context: SetupContext | GenIterContext,
        stmt: GenerateStatement,
        chunk_start: int,
        chunk_end: int,
    ) -> None:
        self._context = context
        self._stmt = stmt
        self._chunk_start = chunk_start
        self._chunk_end = chunk_end
        root = context.root
        self._source_scripted = root.source_scripted(stmt.source_script)
        self._separator = stmt.separator or root.default_separator
        # A where= condition runs once per chunk on the whole file, not once per page.
        self._weight_column = (
            stmt.weight_column
            if stmt.source is not None and source_file_format(stmt.source) is SourceFileFormat.WEIGHTED_ENTITY_CSV
            else None
        )
        self._loads_all = (
            stmt.distribution.needs_whole_pool(stmt.unique) or stmt.where is not None or self._weight_column is not None
        )
        self._rows: list[dict[str, object]] | None = None
        self._build_from_source = True

    def read_page(self, page_start: int, page_end: int) -> tuple[list[dict[str, object]], bool]:
        """Read a page directly or slice it from this chunk's stable source selection."""
        stmt = self._stmt
        if not self._loads_all:
            return load_generate_source(
                self._context,
                stmt,
                stmt.source,
                self._separator,
                self._source_scripted,
                DataSourcePagination(skip=page_start, limit=page_end - page_start),
            )

        if self._rows is None:
            pool, self._build_from_source = load_generate_source(
                self._context, stmt, stmt.source, self._separator, self._source_scripted, None
            )
            # An ordered where= read shuffles nothing, so it draws no seed from the run's stream.
            seed = (
                0
                if stmt.distribution is SourceDistribution.ORDERED and not stmt.unique
                else self._context.root.stable_distribution_seed(stmt.full_name)
            )
            chunk = DataSourcePagination(skip=self._chunk_start, limit=self._chunk_end - self._chunk_start)
            if self._weight_column is not None:
                self._rows = _get_weighted_data(pool, self._weight_column, chunk, seed)
            elif stmt.unique:
                self._rows = get_unique_data(pool, chunk, seed, f"<generate> '{stmt.name}'")
            elif stmt.distribution is SourceDistribution.ORDERED:
                # A where= pool is already in file order. Cyclic selections retain independent row copies.
                selected = select_row_iterator(pool, chunk, bool(stmt.cyclic))
                self._rows = [deepcopy(row) for row in islice(selected, chunk.limit)] if stmt.cyclic else list(selected)
            else:
                self._rows = get_distributed_data(pool, chunk, stmt.cyclic, seed, stmt.distribution)

        return self._rows[page_start - self._chunk_start : page_end - self._chunk_start], self._build_from_source


def _get_weighted_data(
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
