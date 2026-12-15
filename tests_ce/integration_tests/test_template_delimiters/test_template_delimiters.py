# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Check the same scoped templates through Authoring and regular execution."""

from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import LintRequest, ReadyBuild, RunRequest
from datamimic_ce.errors import IssueCode, TaskConfigError
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

ENTRY = PurePosixPath("datamimic.xml")


@pytest.mark.parametrize(
    ("override", "text"),
    [
        ('defaultVariablePrefix="@"', "ok | [[id]]"),
        ('defaultVariablePrefix=""', "@id]] | ok"),
        ('defaultVariableSuffix=""', "@id]] | ok"),
        ("", "@id]] | ok"),
    ],
)
def test_include_inherits_each_marker_without_changing_later_rows(project_dir: Path, override: str, text: str) -> None:
    step = project_dir / "child.xml"
    step.write_text(step.read_text(encoding="utf-8").replace('defaultVariablePrefix="@"', override), encoding="utf-8")
    expected = {
        "child": [{"id": "ok", "text": text}],
        "orders": [
            {"id": i, "label": {"#text": f"order {i}", "@code": f"item {i}"}, "text": f"{i} | @id]] | __id__"}
            for i in (1, 2)
        ],
    }
    run = DataMimicTest(test_dir=project_dir, filename=ENTRY.name, capture_test_result=True)
    run.test_with_timer()
    assert run.capture_result() == expected
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    xml = (project_dir / ENTRY).read_text(encoding="utf-8")
    lint = app.lint(LintRequest(xml=xml))
    assert lint.ok, lint.diagnostics
    sample = app.dry_run(RunRequest(xml=xml, descriptor_path=ENTRY, max_count=3))
    assert sample.ok, sample.diagnostics
    build = app.build()
    assert isinstance(build, ReadyBuild), build.diagnostics
    for products in (sample.products, build.evidence):
        assert {p.name: list(p.rows) for p in products} == expected


def test_only_active_markers_evaluate_an_unknown_name(project_dir: Path) -> None:
    path = project_dir / ENTRY
    xml = path.read_text(encoding="utf-8").replace("[[id]] | @id]] | __id__", "[[missing_id]]")
    path.write_text(xml, encoding="utf-8")
    run = DataMimicTest(test_dir=project_dir, filename=ENTRY.name, capture_test_result=True)
    with pytest.raises(TaskConfigError, match="missing_id") as caught:
        run.test_with_timer()
    assert caught.value.issue_code is IssueCode.TASK_EXPRESSION_EVAL_FAILED
