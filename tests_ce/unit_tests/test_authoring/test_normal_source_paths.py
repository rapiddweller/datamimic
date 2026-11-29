# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

"""Normal execution is not bounded: an absolute source outside the project keeps its original behavior.

The same descriptor is run by the CLI, by the Python API and by `run-project`. The first two must read the outside
file when it exists and report the located I101 when it does not. `run-project` proves with bounded Build first, so
it refuses the source there; its unverified path runs the real CLI and must read the file. Entry and included step
are both covered; the tests run unchanged on Windows and Linux.
"""

import json
from pathlib import Path
from xml.sax.saxutils import escape

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.project_run import ProjectRunRequest
from datamimic_ce.authoring.domain.requests import PROJECT_ACCEPTANCE_PATH, PROJECT_ENTRY_PATH
from datamimic_ce.errors import MissingSourceError, SourceOutsideProjectError
from datamimic_ce.interfaces.cli import app
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

_EXPECTED_ROWS = [{"code": "A"}, {"code": "B"}]
_MISSING = "Source file 'rows.ent.csv' not found."
_CLI_MISSING = "Source file 'rows.ent.csv' not found"


def _project(tmp_path: Path, *, in_step: bool, with_source: bool) -> tuple[Path, str]:
    """Write a project beside an outside directory; return the project root and the descriptor holding the source."""
    project = tmp_path / "project"
    outside = tmp_path / "outside"
    project.mkdir()
    outside.mkdir()
    source = outside / "rows.ent.csv"
    if with_source:
        source.write_text("code\nA\nB\n", encoding="utf-8")
    element = (
        f'<generate name="rows" source="{escape(source.as_posix())}" distribution="ordered" '
        'count="2" target="JSON" exportUri="results"/>'
    )
    if in_step:
        (project / "model").mkdir()
        (project / "model" / "10_rows.xml").write_text(f"<setup>\n{element}\n</setup>\n", encoding="utf-8")
        entry = '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
        step = "model/10_rows.xml"
    else:
        entry = f'<setup rngSeed="1">\n{element}\n</setup>\n'
        step = "datamimic.xml"
    (project / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    (project / "acceptance").mkdir()
    (project / PROJECT_ACCEPTANCE_PATH).write_text(
        '{"version": "5.0", "expectations": [{"kind": "exact_count", '
        '"subject": {"kind": "product", "product": "rows"}, "count": 2}]}',
        encoding="utf-8",
    )
    return project, step


def _exported_rows(project: Path) -> list[object]:
    paths = sorted((project / "output" / "results").glob("rows*.json"))
    return [row for path in paths for row in json.loads(path.read_text(encoding="utf-8"))]


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_datamimic_run_still_reads_an_absolute_source_outside_the_project(tmp_path: Path, in_step: bool) -> None:
    project, _ = _project(tmp_path, in_step=in_step, with_source=True)

    result = CliRunner().invoke(app, ["run", str(project / PROJECT_ENTRY_PATH), "--task-id", "normal-source"])

    assert result.exit_code == 0, result.output
    assert "I605" not in result.output
    assert _exported_rows(project) == _EXPECTED_ROWS


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_datamimic_run_still_reports_a_missing_absolute_source_as_located_i101(tmp_path: Path, in_step: bool) -> None:
    project, step = _project(tmp_path, in_step=in_step, with_source=False)

    result = CliRunner().invoke(app, ["run", str(project / PROJECT_ENTRY_PATH), "--task-id", "normal-source"])

    assert result.exit_code == 1
    assert "I101" in result.output
    assert _CLI_MISSING in result.output
    assert step in result.output
    assert "I605" not in result.output


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_python_api_still_reads_an_absolute_source_outside_the_project(tmp_path: Path, in_step: bool) -> None:
    project, _ = _project(tmp_path, in_step=in_step, with_source=True)

    engine = DataMimicTest(test_dir=project, filename=PROJECT_ENTRY_PATH, capture_test_result=True)
    engine.test_with_timer()

    assert engine.capture_result()["rows"] == _EXPECTED_ROWS


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_python_api_still_reports_a_missing_absolute_source_as_located_i101(tmp_path: Path, in_step: bool) -> None:
    project, step = _project(tmp_path, in_step=in_step, with_source=False)
    engine = DataMimicTest(test_dir=project, filename=PROJECT_ENTRY_PATH, capture_test_result=True)

    with pytest.raises(MissingSourceError) as caught:
        engine.test_with_timer()

    error = caught.value
    assert not isinstance(error, SourceOutsideProjectError)
    assert error.build_reason == _MISSING
    assert error.location is not None
    assert (error.location.descriptor_path, error.location.line) == (step, 2)
    assert (error.location.element_tag, error.location.attribute) == ("generate", "source")
    assert error.location.include_chain == (("datamimic.xml",) if in_step else ())
    assert "I605" not in str(error)


def test_run_project_still_proves_an_absolute_source_in_bounded_build(tmp_path: Path) -> None:
    """The verified project path runs bounded Build, whose workspace policy already refused outside sources."""
    project, step = _project(tmp_path, in_step=True, with_source=True)

    result = create_authoring_application(project, descriptor_path=PROJECT_ENTRY_PATH).run_project(ProjectRunRequest())

    assert result.outcome == "not_run"
    assert result.not_run_reason == "build_rejected"
    assert result.build is not None and result.build.outcome == "rejected"
    assert any(
        item.code == "I605" and item.location is not None and item.location.file == step
        for item in result.build.diagnostics
    )


def test_run_project_unverified_still_runs_the_real_project_with_an_absolute_source(tmp_path: Path) -> None:
    """Skipping Build leaves the real CLI run, so it reads the same outside file that `datamimic run` accepts."""
    project, _ = _project(tmp_path, in_step=True, with_source=True)

    result = create_authoring_application(project, descriptor_path=PROJECT_ENTRY_PATH).run_project_unverified(
        ProjectRunRequest(allow_side_effects=True, timeout_seconds=120), True
    )

    assert result.outcome == "completed", result.model_dump_json()
    assert result.execution is not None and result.execution.exit_code == 0
    assert _exported_rows(project) == _EXPECTED_ROWS
