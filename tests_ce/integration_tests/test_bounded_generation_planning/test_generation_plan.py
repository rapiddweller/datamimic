# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A bounded plan must explain every row returned through the public Authoring API."""

from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import RunRequest, RunResult
from datamimic_ce.authoring.domain.capture import CaptureStatus
from datamimic_ce.errors import IssueCode


def _run(project: Path, entry: str, limit: int) -> RunResult:
    path = PurePosixPath(entry)
    app = create_authoring_application(project, descriptor_path=path)
    xml = (project / path).read_text(encoding="utf-8")
    return app.dry_run(RunRequest(xml=xml, descriptor_path=path, max_count=limit, sample_rows=6))


def test_entity_in_another_store_is_not_a_second_producer(project_dir: Path) -> None:
    result = _run(project_dir, "sources.xml", 6)
    assert result.ok, result.diagnostics
    products = {p.name: p for p in result.products}
    assert products["previous"].rows == ({"version": "old"},) * 2
    reader = products["reader"]
    assert reader.rows == products["current"].rows == ({"version": "new", "id": 1}, {"version": "new", "id": 2})
    assert reader.capture.status is CaptureStatus.EXHAUSTED
    assert reader.capture.requested == reader.capture.observed == 2


def test_a_memstore_reader_cannot_skip_a_physical_file_offset(project_dir: Path) -> None:
    path = project_dir / "sources.xml"
    xml = path.read_text(encoding="utf-8").replace('source="live"', 'source="live" offset="1"')
    path.write_text(xml, encoding="utf-8")
    result = _run(project_dir, "sources.xml", 6)
    assert not result.ok
    assert result.diagnostics[0].code == IssueCode.GENERATE_OFFSET_UNSUPPORTED_MEMSTORE
    assert not result.products


@pytest.mark.parametrize("limit", [6, 7])
def test_range_is_evaluated_per_parent_and_charged_to_one_run(project_dir: Path, limit: int) -> None:
    result = _run(project_dir, "counts.xml", limit)
    assert result.ok, result.diagnostics
    products = {p.name: p for p in result.products}
    assert products["parents"].rows == ({"id": 1}, {"id": 2})
    assert products["items"].rows == ({"parent_id": 1},) * 2 + ({"parent_id": 2},) * 2
    assert all(p.capture.complete and p.capture.limit == limit for p in result.products)


def test_two_series_request_six_rows(project_dir: Path) -> None:
    result = _run(project_dir, "series.xml", 6)
    assert result.ok, result.diagnostics
    (readings,) = result.products
    assert readings.capture.status is CaptureStatus.COMPLETE
    assert readings.capture.requested == readings.capture.observed == len(readings.rows) == 6
    assert readings.rows[:3] == readings.rows[3:]


@pytest.mark.parametrize(
    ("entry", "code"),
    [
        ("counts.xml", IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED),
        ("series.xml", IssueCode.TASK_COUNT_ABOVE_BOUNDED_LIMIT),
    ],
)
def test_six_rows_cannot_fit_a_budget_of_five(project_dir: Path, entry: str, code: IssueCode) -> None:
    result = _run(project_dir, entry, 5)
    assert not result.ok
    assert result.diagnostics[0].code == code
    assert not result.products
