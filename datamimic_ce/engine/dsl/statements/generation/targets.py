# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

from datamimic_ce.engine.dsl.vocabulary.enums.operation_enums import split_targets

EffectiveTargets = set[str]


def parse_consumer(consumer_string: str | None) -> EffectiveTargets:
    """Parse consumer targets, splitting commas outside parentheses."""
    return set(split_targets(consumer_string))


def resolve_target_entity(target_entity: str | None, type_: str | None, name: str) -> str:
    """Resolve the declared output entity by targetEntity, type, then name."""
    return target_entity or type_ or name
