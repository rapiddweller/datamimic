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
