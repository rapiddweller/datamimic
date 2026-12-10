# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from datamimic_ce.engine.dsl.statements.generation.targets import EffectiveTargets, resolve_target_entity
from datamimic_ce.engine.dsl.vocabulary.constants.attribute_constants import META_TARGET_ENTITY, META_TYPE
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.dsl.vocabulary.enums.operation_enums import ExportOperation
from datamimic_ce.engine.io.clients.operations import is_database_client, is_mongodb_client, rdbms_client_dbms
from datamimic_ce.engine.io.contracts import ExportMetadata
from datamimic_ce.engine.io.source_scope import SourceScope


def resolve_target_entity_from_metadata(name: str, metadata: ExportMetadata | Mapping[str, str] | None) -> str:
    """Resolve an output entity from exporter metadata."""
    md = metadata or {}
    return resolve_target_entity(md.get(META_TARGET_ENTITY), md.get(META_TYPE), name)


@dataclass(frozen=True)
class TargetFacts:
    configured_clients: Mapping[str, Dbms | None]
    has_mongodb_upsert: bool
    source_is_database: bool


def describe_targets(scope: SourceScope, targets: EffectiveTargets, source: str | None = None) -> TargetFacts:
    """Inspect only the bindings named by the authored effective target set and source."""
    configured: dict[str, Dbms | None] = {}
    has_mongodb_upsert = False
    for target in targets:
        parsed = ExportOperation.from_target(target)
        name = parsed[0] if parsed is not None else target
        if name != target and (exact := scope._clients.get(target)) is not None:
            configured[target] = rdbms_client_dbms(exact)
        client = scope._clients.get(name)
        if client is None:
            continue
        if name not in configured:
            configured[name] = rdbms_client_dbms(client)
        if parsed is not None and parsed[1] is ExportOperation.UPSERT and is_mongodb_client(client):
            has_mongodb_upsert = True
    return TargetFacts(
        configured, has_mongodb_upsert, source is not None and is_database_client(scope._clients.get(source))
    )
