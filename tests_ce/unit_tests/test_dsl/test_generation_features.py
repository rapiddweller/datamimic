# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

from datamimic_ce.engine.dsl.api import (
    DescriptorParser,
    GenerationFeatures,
    GeneratorUse,
    find_positional_key,
    generation_features,
    iter_generate_statements,
)
from datamimic_ce.engine.io.api import load_connection_profile
from datamimic_ce.engine.runtime.tasks.generate.policies.single_process_policy import resolve_single_process


def test_planning_sees_unexecuted_branches_without_following_includes_or_leaking_into_siblings() -> None:
    descriptor = Path(__file__).with_name("generation_features.xml")
    setup = DescriptorParser.parse(descriptor, None, "production", profile_loader=load_connection_profile)
    orders, items, independent = iter_generate_statements(setup)
    assert generation_features(orders) == GenerationFeatures(
        has_unique_or_composite=True,
        has_include=True,
        entities=("Patient",),
        generators=(
            GeneratorUse("IncrementGenerator", None),
            GeneratorUse("SequenceTableGenerator", "ledger"),
            GeneratorUse("IncrementGenerator", None),
        ),
    )
    assert generation_features(items).generators == (GeneratorUse("SequenceTableGenerator", "ledger"),)
    assert resolve_single_process(orders, 2) == 1
    assert resolve_single_process(independent, 2) is None
    assert orders.num_process == independent.num_process == 2
    assert [key.name for key in orders.direct_keys] == ["order_id", "rank"]
    assert find_positional_key(orders) is None


def test_positional_key_keeps_diagnostic_order_and_visits_inactive_branches():
    xml = (
        '<setup><generate name="rows" count="2">'
        '<key name="first" type="int" min="1" max="4" distribution="step"/>'
        '<condition><if condition="False">'
        '<key name="second" type="int" min="1" max="4" distribution="wedge"/>'
        "</if></condition></generate></setup>"
    )
    setup = DescriptorParser.parse_xml(
        xml, Path("rows.xml"), None, "production", profile_loader=load_connection_profile
    )
    (rows,) = iter_generate_statements(setup)
    assert [key.name for key in rows.direct_keys] == ["first"]
    assert find_positional_key(rows).name == "second"
