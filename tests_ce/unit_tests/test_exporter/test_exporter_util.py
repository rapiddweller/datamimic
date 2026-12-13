# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import pytest

from datamimic_ce.engine.dsl.targets import ExportTarget, parse_export_targets


@pytest.mark.parametrize("empty", ["", " , , ", " \t "])
def test_no_targets(empty: str) -> None:
    assert parse_export_targets(empty) == []


def test_order_duplicates_and_empty_calls_are_preserved() -> None:
    assert parse_export_targets("mongodb.delete, CSV, 'CSV', JSON(), SQL.load, JSON(chunk_size=2)") == [
        ExportTarget("mongodb.delete", None),
        ExportTarget("CSV", None),
        ExportTarget("CSV", None),
        ExportTarget("JSON", {}),
        ExportTarget("SQL.load", None),
        ExportTarget("JSON", {"chunk_size": 2}),
    ]


def test_literal_arguments_remain_data() -> None:
    assert parse_export_targets(
        "mongodb.upsert(document={'id': -1, 'data': [None, {'key': 'value'}]}, overwrite=True),"
        "mongodb.delete(criteria={'age': {'$gt': 18}}), JSON(chunk_size=2, enabled=True, name='sample')"
    ) == [
        ExportTarget("mongodb.upsert", {"document": {"id": -1, "data": [None, {"key": "value"}]}, "overwrite": True}),
        ExportTarget("mongodb.delete", {"criteria": {"age": {"$gt": 18}}}),
        ExportTarget("JSON", {"chunk_size": 2, "enabled": True, "name": "sample"}),
    ]


@pytest.mark.parametrize(
    "expression", ["lambda x: x + 1", "1 + 2", "JSON(chunk_size=my_variable)", "JSON(chunk_size=)"]
)
def test_invalid_expressions_do_not_create_targets(expression: str) -> None:
    with pytest.raises(ValueError):
        parse_export_targets(expression)
