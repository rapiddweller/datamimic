# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

from lxml import etree

from datamimic_ce.engine.dsl.api import DescriptorParser
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.parsers.base.dispatch import parse_sub_elements
from datamimic_ce.engine.dsl.statements.generation.generate_statement import GenerateStatement
from datamimic_ce.engine.io.api import load_connection_profile


def test_new_composite_is_empty_and_setter_remains_compatible() -> None:
    statement = GenerateStatement(GenerateModel(name="rows", count="1"), None)
    assert statement.sub_statements == []
    children = [GenerateStatement(GenerateModel(name="child", count="1"), statement)]
    statement.sub_statements = children
    assert statement.sub_statements is children


def test_nested_and_conditional_assembly_preserves_identity_and_order() -> None:
    xml = """<setup><generate name="outer" count="1">
        <key name="id" constant="1"/>
        <list name="items"><item><key name="value" constant="x"/></item></list>
        <condition>
            <if condition="True"><generate name="inner" count="1"/></if>
            <else><generate name="other" count="1"/></else>
        </condition>
    </generate></setup>"""
    setup = DescriptorParser.parse_xml(
        xml, Path("model.xml"), None, "production", profile_loader=load_connection_profile
    )
    outer = setup.sub_statements[0]
    key, items, condition = outer.sub_statements
    item = items.sub_statements[0]
    value = item.sub_statements[0]
    first, second = condition.sub_statements
    inner, other = first.sub_statements[0], second.sub_statements[0]

    assert [key.name, items.name, condition.name] == ["id", "items", None]
    assert (key.parent_stmt, key.full_name) == (outer, "outer|id")
    assert (items.parent_stmt, items.full_name) == (None, "items")
    assert (item.parent_stmt, item.full_name) == (None, None)
    assert (value.parent_stmt, value.full_name) == (item, "value")
    assert first.parent_stmt is condition and second.parent_stmt is condition
    assert (inner.parent_stmt, inner.full_name) == (outer, "outer|inner")
    assert (other.parent_stmt, other.full_name) == (outer, "outer|other")


def test_included_properties_are_local_to_dispatch(tmp_path: Path) -> None:
    (tmp_path / "values.properties").write_text("field=included\n", encoding="utf-8")
    properties = {"field": "original"}
    first = GenerateStatement(GenerateModel(name="first", count="1"), None)
    second = GenerateStatement(GenerateModel(name="second", count="1"), None)
    xml = etree.fromstring('<generate><include uri="values.properties"/><key name="{field}" constant="x"/></generate>')
    result = parse_sub_elements(tmp_path, xml, properties, first, profile_loader=load_connection_profile)
    other_xml = etree.fromstring('<generate><key name="{field}" constant="x"/></generate>')
    parse_sub_elements(tmp_path, other_xml, properties, second, profile_loader=load_connection_profile)

    assert first.sub_statements is result
    assert first.sub_statements[1].name == "included"
    assert second.sub_statements[0].name == "original"
    assert properties == {"field": "original"}
