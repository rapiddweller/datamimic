# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#843: a missing source file names its project path, step and line, and lint reports a literal one (DM402)."""

from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.linter import lint_source
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, LintRequest, RunRequest
from datamimic_ce.errors import IssueCode, MissingSourceError, locate_missing_source, shown_source_path

_GENERATE = '<generate name="rows" source="{source}" distribution="ordered" count="2"/>'
_KEY = '<generate name="rows" count="2"><key name="c" source="{source}"/></generate>'
_VARIABLE = (
    '<generate name="rows" count="2"><variable name="v" source="{source}" distribution="ordered" cyclic="true"/>'
    '<key name="c" script="v.code"/></generate>'
)
# element, statement template, existing file, missing file; the statement is on line 2 of its file
_SOURCES = {
    "generate": (_GENERATE, "data/entity/rows.ent.csv", "data/entity/row.ent.csv"),
    "key": (_KEY, "data/weighting/codes.wgt.csv", "data/weighting/code.wgt.csv"),
    "variable": (_VARIABLE, "data/entity/rows.ent.csv", "data/entity/row.ent.csv"),
}
_LINE = {"generate": 2, "key": 3, "variable": 3}


def _project(root: Path, element: str, source: str, *, in_step: bool) -> str:
    """Write the project files; return the entry XML. Each statement starts on line 2 of its file."""
    (root / "data" / "entity").mkdir(parents=True)
    (root / "data" / "weighting").mkdir(parents=True)
    (root / "data" / "entity" / "rows.ent.csv").write_text("code\nA\nB\n", encoding="utf-8")
    (root / "data" / "weighting" / "codes.wgt.csv").write_text("A|1\nB|1\n", encoding="utf-8")
    template = _SOURCES[element][0].format(source=source).replace("><", ">\n<")
    if in_step:
        (root / "model").mkdir()
        (root / "model" / "10_rows.xml").write_text(f"<setup>\n{template}\n</setup>\n", encoding="utf-8")
        entry = '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
    else:
        entry = f'<setup rngSeed="1">\n{template}\n</setup>\n'
    (root / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    return entry


def _dm402(root: Path, entry: str) -> list:
    result = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))
    return [item for item in result.diagnostics if item.rule == "DM402"]


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("element", sorted(_SOURCES))
def test_lint_warns_about_a_missing_literal_source_at_its_step_and_line(
    tmp_path: Path, element: str, in_step: bool
) -> None:
    entry = _project(tmp_path, element, _SOURCES[element][2], in_step=in_step)
    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))

    (finding,) = [item for item in result.diagnostics if item.rule == "DM402"]
    # Advisory: the static check must not refuse compile, dry-run or Build, whose run reports the located I101.
    assert result.ok
    assert finding.severity == "warning"
    assert finding.location is not None
    assert finding.location.file == ("model/10_rows.xml" if in_step else "datamimic.xml")
    assert finding.location.include_chain == (("datamimic.xml",) if in_step else ())
    assert (finding.location.element, finding.location.attribute) == (element, "source")
    assert finding.location.line == _LINE[element]


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("element", sorted(_SOURCES))
def test_lint_is_silent_for_an_existing_source(tmp_path: Path, element: str, in_step: bool) -> None:
    entry = _project(tmp_path, element, _SOURCES[element][1], in_step=in_step)
    assert _dm402(tmp_path, entry) == []


@pytest.mark.parametrize(
    "source",
    [
        "{data_file}",  # whole-value property
        "data/entity/{name}.ent.csv",  # braced interpolation
        "data/entity/__name__.ent.csv",  # double-underscore interpolation
        "/no-such-dir/rows.ent.csv",  # absolute: outside the project
        "C:/no-such-dir/rows.ent.csv",  # drive
        "../no-such-dir/rows.ent.csv",  # parent
        "~/rows.ent.csv",  # home
    ],
)
def test_lint_leaves_a_non_literal_or_outside_source_to_the_run(tmp_path: Path, source: str) -> None:
    # <variable> accepts every one of these values; <generate> refuses a braced whole value as an unknown source.
    entry = _project(tmp_path, "variable", source, in_step=False)
    assert _dm402(tmp_path, entry) == []


def test_lint_does_not_treat_a_database_or_memstore_source_as_a_file(tmp_path: Path) -> None:
    entry = (
        '<setup rngSeed="1"><database id="db" dbms="sqlite" database="shop"/><memstore id="mem"/>'
        '<generate name="a" source="db" selector="SELECT 1 AS x" distribution="ordered"/>'
        '<generate name="b" count="1" target="mem"><key name="x" constant="1"/></generate>'
        '<generate name="c" source="mem" type="b" distribution="ordered"/>'
        '<generate name="d" count="1"><variable name="v" source="[1, 2]"/><key name="x" script="v"/></generate>'
        "</setup>"
    )
    (tmp_path / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))
    # ok: the rules ran over a valid document, so the absence of DM402 is a finding, not a parse refusal.
    assert result.ok, result.diagnostics
    assert [item for item in result.diagnostics if item.rule == "DM402"] == []


def test_inline_lint_has_no_project_and_does_not_flag_a_file() -> None:
    result = lint_source('<setup><generate name="rows" source="data/entity/rows.ent.csv" count="1"/></setup>')
    assert [item.rule for item in result.diagnostics if item.rule == "DM402"] == []


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("element", sorted(_SOURCES))
def test_dry_run_names_the_missing_project_path_and_its_line(tmp_path: Path, element: str, in_step: bool) -> None:
    missing = _SOURCES[element][2]
    entry = _project(tmp_path, element, missing, in_step=in_step)

    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).dry_run(
        RunRequest(xml=entry, descriptor_path=PROJECT_ENTRY_PATH)
    )

    assert not result.ok
    (diagnostic,) = [item for item in result.diagnostics if item.code is IssueCode.SOURCE_FILE_NOT_FOUND]
    assert diagnostic.message == f"Source file '{missing}' not found."
    assert str(tmp_path) not in diagnostic.model_dump_json()
    step = "model/10_rows.xml" if in_step else "datamimic.xml"
    assert diagnostic.path == (("include", step) if in_step else ("descriptor", step)) + (element, "source")
    assert diagnostic.location is not None
    assert diagnostic.location.file == step
    assert (diagnostic.location.element, diagnostic.location.attribute) == (element, "source")
    assert diagnostic.location.line == _LINE[element]


@pytest.mark.parametrize(
    ("source", "shown"),
    [
        ("data/entity/rows.ent.csv", "data/entity/rows.ent.csv"),
        ("./data/entity/rows.ent.csv", "data/entity/rows.ent.csv"),
        ("data\\entity\\rows.ent.csv", "data/entity/rows.ent.csv"),
        ("/home/user/rows.ent.csv", "rows.ent.csv"),
        ("C:\\Users\\user\\rows.ent.csv", "rows.ent.csv"),
        ("C:rows.ent.csv", "rows.ent.csv"),
        ("\\\\host\\share\\rows.ent.csv", "rows.ent.csv"),
        ("../outside/rows.ent.csv", "rows.ent.csv"),
        ("data/../../rows.ent.csv", "rows.ent.csv"),
        ("~/rows.ent.csv", "rows.ent.csv"),
    ],
)
def test_a_value_outside_the_project_shows_only_its_file_name(source: str, shown: str) -> None:
    assert shown_source_path(source) == shown
    error = locate_missing_source(MissingSourceError("x"), element_tag="key", line=4, source=source)
    assert error.build_reason == f"Source file '{shown}' not found."
    assert error.location is not None
    assert (error.location.element_tag, error.location.attribute, error.location.line) == ("key", "source", 4)
