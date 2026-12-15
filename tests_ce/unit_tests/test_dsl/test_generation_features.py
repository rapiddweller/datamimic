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
    iter_source_descendants,
)
from datamimic_ce.engine.dsl.vocabulary.enums.distribution_enums import SourceDistribution, declared_source_can_exhaust
from datamimic_ce.engine.io.api import load_connection_profile
from datamimic_ce.engine.runtime.tasks.generate.policies.single_process_policy import resolve_single_process


def test_only_omitted_distribution_gets_the_default_for_exhaustion() -> None:
    assert declared_source_can_exhaust(None, cyclic=False, weight_column=None) is True
    assert declared_source_can_exhaust("", cyclic=False, weight_column=None) is None
    assert declared_source_can_exhaust("unknown", cyclic=False, weight_column=None) is None
    assert declared_source_can_exhaust("cumulated", cyclic=False, weight_column=None) is False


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


def test_reference_preserves_omitted_distribution_and_types_explicit_random() -> None:
    xml = (
        '<setup><generate name="rows" count="1">'
        '<reference name="first" source="db" sourceType="items" sourceKey="id"/>'
        '<reference name="second" source="db" sourceType="items" sourceKey="id" distribution="random"/>'
        "</generate></setup>"
    )
    setup = DescriptorParser.parse_xml(
        xml, Path("rows.xml"), None, "production", profile_loader=load_connection_profile
    )
    (rows,) = iter_generate_statements(setup)
    first, second = rows.sub_statements
    assert first.distribution is None
    assert second.distribution is SourceDistribution.RANDOM


def test_only_unbounded_selector_drives_source_count() -> None:
    xml = (
        '<setup><generate name="query" source="db" selector="select id from items"/>'
        '<generate name="empty" source="db" selector="select id from items" count="0"/>'
        '<generate name="bounded" source="db" selector="select id from items" minCount="1" maxCount="2"/>'
        '<generate name="table" source="db"/></setup>'
    )
    setup = DescriptorParser.parse_xml(
        xml, Path("rows.xml"), None, "production", profile_loader=load_connection_profile
    )
    assert [stmt.needs_selector_source_count for stmt in iter_generate_statements(setup)] == [True, False, False, False]


def test_source_scan_defers_whole_subtrees_but_keeps_later_siblings_in_order():
    xml = """
    <setup>
        <generate name="root" count="2">
            <generate name="local" count="1" source="db" selector="select [[id]]" variablePrefix="[[">
                <generate name="below" count="2" source="rows.csv"/>
            </generate>
            <generate name="implicit" source="db" selector="select 1"/>
            <condition><if condition="True">
                <generate name="constant" count="0" source="db" selector="select 1"/>
            </if></condition>
            <generate name="inherited" count="1" source="db" selector="select {{id}}"/>
            <generate name="last" count="1" source="rows.csv"/>
        </generate>
    </setup>
    """
    setup = DescriptorParser.parse_xml(
        xml, Path("scan.xml"), None, "production", profile_loader=load_connection_profile
    )
    root, local, below, implicit, constant, inherited, last = iter_generate_statements(setup)
    assert list(iter_source_descendants(root, "{{")) == [constant, last]
    assert list(iter_source_descendants(local, "{{")) == [below]
    assert list(iter_source_descendants(implicit, "{{")) == []
    assert list(iter_source_descendants(inherited, "{{")) == []


def test_effective_write_bindings_follow_isolation_and_in_place_rebinding(tmp_path: Path) -> None:
    descriptor = tmp_path / "writes.xml"
    descriptor.write_text(
        '<setup><generate name="orders" count="1" target="db.delete(), CSV"/></setup>', encoding="utf-8"
    )
    setup = DescriptorParser.parse(descriptor, None, "production", profile_loader=load_connection_profile)
    (orders,) = iter_generate_statements(setup)
    assert orders.delete_target == "db.delete"
    assert orders.target_client_ids == {"db", "CSV"}
    original = orders.targets
    orders.restrict_targets({"CSV"})
    assert orders.delete_target is None
    assert orders.target_client_ids == {"CSV"}
    assert original == {"db.delete()", "CSV"}
    orders.targets.remove("CSV")
    orders.targets.add("replacement.clear")
    assert orders.is_statement_operation
    assert orders.target_client_ids == {"replacement"}
    assert orders.operation_target == "replacement.clear"
