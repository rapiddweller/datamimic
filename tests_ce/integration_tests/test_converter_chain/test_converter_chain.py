# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import csv
from pathlib import Path

import pytest

from datamimic_ce.domains.api import RunSeed, converter_bindings
from datamimic_ce.engine.dsl.vocabulary.enums.converter_enums import ConverterEnum
from datamimic_ce.errors import IssueCode, UserErrorBase
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


def test_every_advertised_converter_has_a_factory() -> None:
    assert set(converter_bindings(RunSeed.create(23))) == {item.value for item in ConverterEnum}


def test_mixed_chain_keeps_order_context_and_nested_calls(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "chain.xml", capture_test_result=True)
    engine.test_with_timer()
    expected = [{"code": "[abc_X]!!", "nested": "abcX", "untouched": "AbC"}] * 2
    assert engine.capture_result()["products"] == expected
    with (project_dir / "output" / engine.task_id / "products.csv").open(encoding="utf-8-sig", newline="") as stream:
        assert list(csv.DictReader(stream)) == expected


def test_unknown_converter_stops_before_publication(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "unknown.xml", capture_test_result=True)
    with pytest.raises(UserErrorBase) as failure:
        engine.test_with_timer()
    assert failure.value.issue_code is IssueCode.TASK_UNKNOWN_CONVERTER
    assert not list(project_dir.rglob("*.csv"))
