# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from datamimic_ce.engine.dsl.api import GenerateStatement
from datamimic_ce.engine.dsl.vocabulary.source_capabilities import SourceFileFormat
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    get_weighted_data,
    select_pool,
    select_rows,
)
from datamimic_ce.engine.runtime.contexts.context import SetupContext
from datamimic_ce.engine.runtime.contexts.geniter_context import GenIterContext
from datamimic_ce.engine.runtime.tasks.sources.generate import load_generate_source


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
        declaration = stmt.source_declaration
        source_scripted = root.source_scripted(declaration.source_scripted)
        file_format = stmt.file_format
        self._weight_column = stmt.weight_column if file_format is SourceFileFormat.WEIGHTED_ENTITY_CSV else None
        self._loads_all = stmt.distribution.needs_whole_pool(stmt.unique) or self._weight_column is not None
        # An ordered file needs one decode per worker. For a cyclic read keep the physical pool
        # instead of expanding a small source to the requested count. Templates remain page-local.
        self._ordered_file = not self._loads_all and (
            declaration.where is not None or (file_format is not None and not source_scripted)
        )
        self._rows: list[dict[str, object]] | None = None
        self._build_from_source = True

    def read_page(self, page_start: int, page_end: int) -> tuple[list[dict[str, object]], bool]:
        """Read a page directly or slice it from this chunk's stable source selection."""
        stmt = self._stmt
        if not self._loads_all and not self._ordered_file:
            return load_generate_source(
                self._context, stmt, DataSourcePagination(skip=page_start, limit=page_end - page_start)
            )

        if self._rows is None:
            chunk = self._chunk
            pool, self._build_from_source = load_generate_source(
                self._context, stmt, chunk if self._ordered_file and not stmt.cyclic else None
            )
            if self._ordered_file:
                self._rows = pool
            else:
                seed = self._context.root.stable_distribution_seed(stmt.full_name)
                if self._weight_column is not None:
                    self._rows = get_weighted_data(pool, self._weight_column, chunk, seed)
                else:
                    self._rows = select_pool(
                        pool,
                        chunk,
                        distribution=stmt.distribution,
                        cyclic=stmt.cyclic,
                        seed=seed,
                        unique=stmt.unique,
                        label=f"<generate> '{stmt.name}'",
                    )

        if self._ordered_file and stmt.cyclic:
            page = DataSourcePagination(skip=page_start, limit=page_end - page_start)
            return select_rows(self._rows, page, cyclic=True), self._build_from_source
        return self._rows[page_start - self._chunk.skip : page_end - self._chunk.skip], self._build_from_source
