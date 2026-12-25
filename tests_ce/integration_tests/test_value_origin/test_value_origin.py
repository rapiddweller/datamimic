# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
from pathlib import Path

import pytest

from datamimic_ce.errors import IssueCode, UserErrorBase
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


def test_value_origins_across_pages(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "mixed.xml", capture_test_result=True)
    engine.test_with_timer()
    expected = [
        {
            "id": index,
            "quantity": 4,
            "label": {"#text": f"high{index}", "@unit": "box", "@grade": "high"},
            "text": f"item {index}",
            "tag": "XX",
        }
        for index in (1, 2, 3)
    ]
    assert engine.capture_result()["products"] == expected
    output = project_dir / "output" / engine.task_id / "products.json"
    # JSON flattens XML text nodes. The native capture above retains the attributes.
    assert json.loads(output.read_text(encoding="utf-8")) == [
        {**row, "label": row["label"]["#text"]} for row in expected
    ]


def test_invalid_element_weights_stop_before_publication(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "invalid_weights.xml", capture_test_result=True)
    with pytest.raises(UserErrorBase) as failure:
        engine.test_with_timer()
    assert failure.value.issue_code is IssueCode.TASK_KEY_WEIGHTS_LENGTH
    assert failure.value.location.attribute == "weights"
    assert failure.value.location.element_tag == "element"
    assert not list(project_dir.rglob("*.json"))


def test_scalar_dates_then_cast_then_converters_across_pages(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "conversion.xml", capture_test_result=True)
    engine.test_with_timer()
    assert (
        engine.capture_result()["products"]
        == [{"number": 7, "stamp": {"#text": "2021!", "@month": "02", "@suffix": "ok"}, "formatted": "7 days"}] * 3
    )


@pytest.mark.parametrize("target", ["int", "float"])
@pytest.mark.parametrize("expression", ["1j", "'invalid'"])
def test_failed_cast_precedes_converter(project_dir: Path, target: str, expression: str) -> None:
    descriptor = project_dir / "conversion.xml"
    descriptor.write_text(
        descriptor.read_text(encoding="utf-8").replace(
            'script="day" type="int"', f'script="{expression}" type="{target}" converter="UpperCase"'
        ),
        encoding="utf-8",
    )
    engine = DataMimicTest(project_dir, descriptor.name, capture_test_result=True)
    with pytest.raises(UserErrorBase) as failure:
        engine.test_with_timer()
    assert failure.value.issue_code is IssueCode.TASK_DATATYPE_INVALID
    assert failure.value.location.attribute == "type"
    assert failure.value.location.element_tag == "key"


def test_numeric_conversion_accepts_python_buffers(project_dir: Path) -> None:
    engine = DataMimicTest(project_dir, "numeric_buffers.xml", capture_test_result=True)
    engine.test_with_timer()
    assert engine.capture_result()["products"] == [{"units": 12, "amount": 2.75, "mapped": 34, "mapped_price": 3.5}]
