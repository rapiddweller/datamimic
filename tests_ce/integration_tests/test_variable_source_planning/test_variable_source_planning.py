# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

from pathlib import Path

import pytest

from datamimic_ce.errors import IssueCode, TaskConfigError
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


@pytest.mark.parametrize("page_size", [1, 2, 5])
def test_variable_sources_across_pages(project_dir: Path, page_size: int) -> None:
    descriptor = project_dir / "variables.xml"
    descriptor.write_text(
        descriptor.read_text(encoding="utf-8").replace('pageSize="2"', f'pageSize="{page_size}"'), encoding="utf-8"
    )
    engine = DataMimicTest(test_dir=project_dir, filename=descriptor.name, capture_test_result=True)
    engine.test_with_timer()
    result = engine.capture_result()
    assert result["orders"] == [
        {"chosen": i, "label": label, "selected": i, "again": i, "first": 1, "last": 3, "code": letter}
        for i, label, letter in [(1, "one", "A"), (2, "two", "B"), (3, "three", "C"), (1, "one", "D"), (2, "two", "E")]
    ]
    assert result["samples"] == [{"number": 2, "code": "B"}, {"number": 3, "code": "C"}, {"number": 1, "code": "A"}]


@pytest.mark.parametrize(
    ("filename", "guidance"),
    [("invalid_storage.xml", "setup-scope variables"), ("inherited_scripting.xml", "sourceScripted")],
)
def test_storage_rejects_setup_scope_and_inherited_scripting(project_dir: Path, filename: str, guidance: str) -> None:
    engine = DataMimicTest(test_dir=project_dir, filename=filename, capture_test_result=True)
    with pytest.raises(TaskConfigError, match=guidance) as caught:
        engine.test_with_timer()
    assert caught.value.issue_code is IssueCode.TASK_VARIABLE_SOURCE_UNSUPPORTED
    assert filename in str(caught.value)


def test_empty_sqlite_pool_has_no_expression_fallback(project_dir: Path) -> None:
    engine = DataMimicTest(test_dir=project_dir, filename="empty.xml", capture_test_result=True)
    engine.test_with_timer()
    assert engine.capture_result()["empty"] == [{"no_value": True, "size": 0, "no_row": True}] * 2
