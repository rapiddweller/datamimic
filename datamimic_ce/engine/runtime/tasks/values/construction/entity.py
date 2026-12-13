# DATAMIMIC
# Copyright (c) 2023-2025 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.
# For questions and support, contact: info@rapiddweller.com

from __future__ import annotations

from random import Random
from typing import TYPE_CHECKING

from datamimic_ce.engine.dsl.api import VariableStatement
from datamimic_ce.engine.runtime.contexts.context import Context, SetupContext
from datamimic_ce.engine.runtime.tasks.values.construction.entity_constructor import parse_constructor_string

if TYPE_CHECKING:
    from datamimic_ce.domains.api import BaseDomainService


def create_entity_generator(
    ctx: Context, entity_name: str, dataset: str, statement: VariableStatement
) -> BaseDomainService:
    from datamimic_ce.domains.api import DemographicConfig, create_entity_service, spawn_rng

    entity_class_name, kwargs = parse_constructor_string(entity_name)
    kwargs.setdefault("dataset", dataset)
    root = ctx.root
    demographic_context = root.demographic_context
    demo_cfg = None
    if any(
        value is not None
        for value in (statement.age_min, statement.age_max, statement.conditions_include, statement.conditions_exclude)
    ):
        includes = (
            frozenset(value.strip() for value in (statement.conditions_include or "").split(",") if value.strip())
            if statement.conditions_include is not None
            else None
        )
        excludes = (
            frozenset(value.strip() for value in (statement.conditions_exclude or "").split(",") if value.strip())
            if statement.conditions_exclude is not None
            else None
        )
        demo_cfg = DemographicConfig(
            age_min=statement.age_min,
            age_max=statement.age_max,
            conditions_include=includes,
            conditions_exclude=excludes,
        )
    rng_obj = Random(statement.rng_seed) if statement.rng_seed is not None else None
    if demo_cfg is None and demographic_context is not None and demographic_context.overrides is not None:
        demo_cfg = demographic_context.overrides
    if rng_obj is None and demographic_context is not None:
        rng_obj = spawn_rng(demographic_context.rng)
    if rng_obj is None:
        rng_obj = root.derive_seeded_rng()
    demographic_sampler = demographic_context.sampler if demographic_context is not None else None

    if not isinstance(root, SetupContext):
        raise RuntimeError("Domain entity generation requires the setup context as root")
    service = create_entity_service(
        entity_class_name,
        kwargs,
        registry=root.domain_identifier_registry,
        demographic_config=demo_cfg,
        demographic_sampler=demographic_sampler,
        rng=rng_obj,
    )
    if service is None:
        raise ValueError(f"Entity '{entity_name}' is not supported in the domain architecture.")
    return service
