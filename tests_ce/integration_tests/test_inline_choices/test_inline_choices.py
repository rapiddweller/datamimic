# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Compare the declared choice vocabulary with actual seeded draws."""

from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.contracts import LintRequest, ReadyBuild, RejectedBuild, RunRequest
from datamimic_ce.authoring.domain.acceptance_contract import AcceptanceProjectionError
from datamimic_ce.authoring.domain.expectations import AllowedValuesExpectation
from datamimic_ce.authoring.domain.requests import BuildRequestV5
from datamimic_ce.authoring.projection.acceptance import project_acceptance
from datamimic_ce.errors import IssueCode, TaskConfigError
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

ENTRY = PurePosixPath("datamimic.xml")


def _vocabularies(xml: str) -> dict[str, tuple[object, ...]]:
    codec = CeDmJsonCodec()
    document = codec.compile(codec.decompile(xml)).document
    spec = project_acceptance(BuildRequestV5(), document)
    return {
        check.expectation.field: check.expectation.values
        for check in spec.checks
        if isinstance(check.expectation, AllowedValuesExpectation)
    }


def test_indexed_and_unique_choices_across_pages(project_dir: Path) -> None:
    xml = (project_dir / ENTRY).read_text(encoding="utf-8")
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    lint = app.lint(LintRequest(xml=xml))
    assert lint.ok, lint.diagnostics
    assert _vocabularies(xml) == {
        "code": ("low", "high"),
        "number": (2, 4),
        "category": (3, 8),
        "letter": ("a", "b"),
        "optional": (None,),
    }
    run = DataMimicTest(project_dir, ENTRY.name, capture_test_result=True)
    run.test_with_timer()
    rows = run.capture_result()["orders"]
    # Set iteration order is a Python detail. Compare actual draws across execution paths below.
    assert sorted(row["category"] for row in rows) == [3, 8]
    assert [{k: v for k, v in row.items() if k != "category"} for row in rows] == [
        {
            "code": "high",
            "number": number,
            "letter": "b",
            "optional": None,
            "label": {"#text": "low", "@rank": 2},
        }
        for number in (2, 4)
    ]
    sample = app.dry_run(RunRequest(xml=xml, descriptor_path=ENTRY, max_count=2))
    assert sample.ok, sample.diagnostics
    build = app.build()
    assert isinstance(build, ReadyBuild), build.diagnostics
    for products in (sample.products, build.evidence):
        assert [(p.name, p.rows) for p in products] == [("orders", tuple(rows))]


@pytest.mark.parametrize(
    ("values", "extra", "attribute", "issue"),
    [
        ("{2: 'two'}", "", "values", IssueCode.TASK_VALUES_INVALID),
        ("{0: 'zero', 2: 'two'}", "", "values", IssueCode.TASK_VALUES_INVALID),
        ("{1,2}", "", "values", IssueCode.TASK_VALUES_INVALID),
        ("[]", "", "values", IssueCode.TASK_VALUES_INVALID),
        ("1,1", 'weights="1"', "weights", IssueCode.TASK_KEY_WEIGHTS_LENGTH),
        ("1,2", 'weights="1,2,3"', "weights", IssueCode.TASK_KEY_WEIGHTS_LENGTH),
        ("1,2", 'weights="0,0"', "weights", IssueCode.TASK_KEY_WEIGHTS_NOT_NUMERIC),
    ],
)
def test_invalid_choice_stops_before_file_delivery(
    project_dir: Path, values: str, extra: str, attribute: str, issue: IssueCode
) -> None:
    template = (project_dir / "invalid.xml").read_text(encoding="utf-8")
    xml = template.replace("{2: 'two'}", values).replace('name="code"', f'name="code" {extra}')
    (project_dir / ENTRY).write_text(xml, encoding="utf-8")
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    lint = app.lint(LintRequest(xml=xml))
    sample = app.dry_run(RunRequest(xml=xml, descriptor_path=ENTRY, max_count=1))
    build = app.build()
    assert not lint.ok and not sample.ok
    assert isinstance(build, RejectedBuild)
    for result in (lint, sample, build):
        finding = next(d for d in result.diagnostics if d.rule == "DM105")
        assert finding.location and finding.location.attribute == attribute
    with pytest.raises(AcceptanceProjectionError) as rejected:
        _vocabularies(xml)
    assert rejected.value.diagnostics[0].path[-1] == attribute
    run = DataMimicTest(project_dir, ENTRY.name, capture_test_result=True)
    with pytest.raises(TaskConfigError) as failure:
        run.test_with_timer()
    assert failure.value.issue_code is issue
    assert failure.value.location.attribute == attribute
    assert not list((project_dir / "output").rglob("*.json"))
