# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

"""Central registry of features CE runs single-process.

One place to maintain WHICH features force single-process, the user-facing reason, and
the Enterprise (EE) scaling recommendation. Add a feature here (not scattered in the
worker logic) to make CE serialise it; ``resolve_single_process`` is the single entry
point used by the generate task.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from datamimic_ce.engine.dsl.api import GenerateStatement, GenerationFeatures, generation_features
from datamimic_ce.engine.dsl.targets import EffectiveTargets, ExportOperation
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.api import SourceScope, describe_targets
from datamimic_ce.engine.runtime.logging import control_value, logger
from datamimic_ce.engine.runtime.tasks.values.construction.entity_constructor import parse_constructor_string
from datamimic_ce.engine.runtime.tasks.values.construction.factory import generator_class_name
from datamimic_ce.engine.runtime.tasks.values.construction.global_increment import GlobalIncrementGenerator
from datamimic_ce.engine.runtime.tasks.values.construction.sequence_table import SequenceTableGenerator


@dataclass(frozen=True)
class _PolicyContext:
    statement: GenerateStatement
    features: GenerationFeatures
    seeded: bool
    sources: SourceScope | None
    generators: Mapping[str, object] | None


def _uses_global_constraint(context: _PolicyContext) -> bool:
    return context.features.has_unique_or_composite


def _uses_domain_identifiers(context: _PolicyContext) -> bool:
    from datamimic_ce.domains.api import get_entity_spec

    # Deferred includes may allocate identifiers. Never resolve a dynamic URI while planning.
    if context.features.has_include:
        return True
    for entity in context.features.entities:
        entity_name, _kwargs = parse_constructor_string(entity)
        spec = get_entity_spec(entity_name)
        if spec is not None and any(field.unique_identifier_format is not None for field in spec.attributes):
            return True
    return False


def _uses_global_increment(context: _PolicyContext) -> bool:
    """Keep counters in their owning process, including explicitly named instances."""
    for use in context.features.generators:
        expression = use.expression.strip()
        if generator_class_name(expression) == GlobalIncrementGenerator.__name__ or (
            context.generators is not None and isinstance(context.generators.get(expression), GlobalIncrementGenerator)
        ):
            return True
    return False


def _has_delete_target(context: _PolicyContext) -> bool:
    return any(operation is ExportOperation.DELETE for _, operation in context.statement.client_operations)


def _creates_table(context: _PolicyContext) -> bool:
    return context.statement.create_table is not None


def _seeded(context: _PolicyContext) -> bool:
    """Per-worker RNGs restart on each worker. CE keeps seeded output independent of core count."""
    return context.seeded


def _uses_mysql_sequence(context: _PolicyContext) -> bool:
    if context.sources is None:
        return False

    named_sources: EffectiveTargets = {
        use.key_database
        for use in context.features.generators
        if use.key_database is not None and generator_class_name(use.expression) == SequenceTableGenerator.__name__
    }
    if not named_sources:
        return False
    configured = describe_targets(context.sources, named_sources, None).configured_clients
    return any(configured.get(database) is Dbms.MYSQL for database in named_sources)


@dataclass(frozen=True)
class SingleProcessPolicy:
    """One feature CE serialises. ``ee_scalable`` adds the Enterprise upgrade hint to the log."""

    feature: str
    applies: Callable[[_PolicyContext], bool]
    reason: str
    ee_scalable: bool


# THE registry — the single place to maintain CE's single-process policies.
POLICIES: tuple[SingleProcessPolicy, ...] = (
    SingleProcessPolicy(
        feature="mysql-sequence",
        applies=_uses_mysql_sequence,
        reason="MySQL SequenceTableGenerator has no atomic native sequence reservation",
        ee_scalable=False,
    ),
    SingleProcessPolicy(
        feature="unique/composite",
        applies=_uses_global_constraint,
        reason="'unique'/'composite' is a global cross-row constraint",
        ee_scalable=True,
    ),
    SingleProcessPolicy(
        feature="domain-identifier",
        applies=_uses_domain_identifiers,
        reason="domain identifiers require one run-wide allocation scope, including pages and deferred includes",
        ee_scalable=True,
    ),
    SingleProcessPolicy(
        feature="global-increment",
        applies=_uses_global_increment,
        reason="GlobalIncrementGenerator counters are local to one root setup context, including pages",
        ee_scalable=False,
    ),
    SingleProcessPolicy(
        feature="delete",
        applies=_has_delete_target,
        reason="delete operations run sequentially",
        ee_scalable=False,
    ),
    SingleProcessPolicy(
        feature="create-table",
        applies=_creates_table,
        reason="createTable creates the table once, from the first page, before any row is written",
        ee_scalable=False,
    ),
    SingleProcessPolicy(
        feature="seeded",
        applies=_seeded,
        reason="rngSeed is set — seeded generation runs single-process to stay reproducible across machines",
        ee_scalable=True,
    ),
)

_EE_HINT = " Multiprocess scaling of this is an Enterprise (EE) feature."


def resolve_single_process(
    stmt: GenerateStatement,
    requested_workers: int,
    seeded: bool = False,
    sources: SourceScope | None = None,
    *,
    generators: Mapping[str, object] | None = None,
) -> int | None:
    """Return 1 if any single-process policy applies to ``stmt`` (logging once when it overrides
    a multiprocess request, with the EE recommendation where the feature is EE-scalable), else
    None so the caller keeps ``requested_workers``. ``seeded`` = a <setup rngSeed> is in effect."""
    context = _PolicyContext(stmt, generation_features(stmt), seeded, sources, generators)
    for policy in POLICIES:
        if not policy.applies(context):
            continue
        if requested_workers > 1:
            hint = _EE_HINT if policy.ee_scalable else ""
            logger.info(
                "CONTROL | kind=policy | policy=%s | stmt=%s | override_workers=%s -> %s | reason=%s",
                policy.feature,
                control_value(stmt.full_name),
                requested_workers,
                1,
                policy.reason + hint,
            )
        return 1
    return None
