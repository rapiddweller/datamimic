"""Runtime source operations for reference statements."""

from datamimic_ce.engine.dsl.api import (
    ReferenceStatement,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution
from datamimic_ce.engine.io.api import (
    DataSourcePagination,
    ReferenceSourceRequest,
    read_reference,
)
from datamimic_ce.engine.runtime.contexts.context import Context


def reference_uses_shared_cycle(stmt: ReferenceStatement) -> bool:
    """Whether an unpaged reference needs root-owned rotation across rebuilt tasks."""
    return bool(stmt.cyclic) or stmt.distribution not in (None, SourceDistribution.RANDOM)


def load_reference_source(
    context: Context,
    stmt: ReferenceStatement,
    pagination: DataSourcePagination | None,
) -> list[dict[str, object]]:
    """Load, map and select reference rows behind one typed datasource boundary."""
    return read_reference(
        context.root.sources,
        ReferenceSourceRequest(
            source=stmt.source,
            source_type=stmt.source_type,
            keys=stmt.source_keys,
            target_fields=stmt.targets,
            name=stmt.name,
            page=pagination,
            distribution=stmt.distribution,
            cyclic=stmt.cyclic,
            unique=stmt.unique,
            seed=lambda: context.root.stable_distribution_seed(stmt.full_name),
            rng=lambda: context.rng,
        ),
    )
