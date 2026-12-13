# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from random import Random

from datamimic_ce.engine.dsl.api import (
    EL_GENERATE,
    GenerateStatement,
)
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import (
    SourceFileFormat,
    source_file_format,
    source_file_format_for,
)
from datamimic_ce.engine.io.api import DataSourcePagination, get_distributed_data, get_unique_data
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
        self._chunk = DataSourcePagination(skip=chunk_start, limit=chunk_end - chunk_start)
        root = context.root
        self._source_scripted = root.source_scripted(stmt.source_script)
        self._separator = stmt.separator or root.default_separator
        self._weight_column = (
            stmt.weight_column
            if stmt.source is not None and source_file_format(stmt.source) is SourceFileFormat.WEIGHTED_ENTITY_CSV
            else None
        )
        self._loads_all = stmt.distribution.needs_whole_pool(stmt.unique) or self._weight_column is not None
        # IO already decodes an entire file for a read. Keep just this worker's ordered rows.
        # Scripted templates need page-local evaluation. Avoid expanding a cyclic input to the full
        # requested count, except for where= which must evaluate once per chunk.
        self._read_chunk = not self._loads_all and (
            stmt.where is not None
            or (
                stmt.source is not None
                and not self._source_scripted
                and not stmt.cyclic
                and source_file_format_for(EL_GENERATE, stmt.source) is not None
            )
        )
        self._rows: list[dict[str, object]] | None = None
        self._build_from_source = True

    def read_page(self, page_start: int, page_end: int) -> tuple[list[dict[str, object]], bool]:
        """Read a page directly or slice it from this chunk's stable source selection."""
        stmt = self._stmt
        if not self._loads_all and not self._read_chunk:
            return load_generate_source(
                self._context,
                stmt,
                stmt.source,
                self._separator,
                self._source_scripted,
                DataSourcePagination(skip=page_start, limit=page_end - page_start),
            )

        if self._rows is None:
            chunk = self._chunk
            pool, self._build_from_source = load_generate_source(
                self._context,
                stmt,
                stmt.source,
                self._separator,
                self._source_scripted,
                chunk if self._read_chunk else None,
            )
            if self._read_chunk:
                self._rows = pool
            else:
                seed = self._context.root.stable_distribution_seed(stmt.full_name)
                if self._weight_column is not None:
                    self._rows = _get_weighted_data(pool, self._weight_column, chunk, seed)
                elif stmt.unique:
                    self._rows = get_unique_data(pool, chunk, seed, f"<generate> '{stmt.name}'")
                else:
                    self._rows = get_distributed_data(pool, chunk, stmt.cyclic, seed, stmt.distribution)

        return self._rows[page_start - self._chunk.skip : page_end - self._chunk.skip], self._build_from_source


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
