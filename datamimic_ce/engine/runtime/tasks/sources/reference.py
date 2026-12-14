"""Runtime source operations for reference statements."""

from datamimic_ce.engine.dsl.api import ReferenceStatement
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    read_reference,
)
from datamimic_ce.engine.runtime.contexts.context import Context


def load_reference_source(
    context: Context,
    stmt: ReferenceStatement,
    pagination: DataSourcePagination | None,
) -> list[dict[str, object]]:
    """Load, map and select reference rows behind one typed datasource boundary."""
    return read_reference(
        context.root.sources,
        stmt.declaration,
        pagination,
        seed=lambda: context.root.stable_distribution_seed(stmt.full_name),
        rng=lambda: context.rng,
    )
