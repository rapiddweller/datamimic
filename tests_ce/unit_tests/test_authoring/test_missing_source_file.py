# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#843: a missing source file names its project path, step and line, and lint reports a literal one (DM402)."""

import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.linter import lint_source
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, LintRequest, RunRequest
from datamimic_ce.errors import (
    InvalidLocaleError,
    IssueCode,
    MissingSourceError,
    SourceOutsideProjectError,
    bounded_source_read_scope,
    invalid_locale_error,
    located_source_read,
    shown_source_path,
    source_leaves_project,
    source_outside_reason,
)
from datamimic_ce.interfaces.cli import app
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest


@dataclass(frozen=True)
class _Reader:
    """One source reader: its element as written, the statement (``{source}`` is the value), an existing and a
    missing project file, and the line of the reading element in its file."""

    element: str
    template: str
    existing: str
    missing: str
    line: int


_READERS = {
    "generate": _Reader(
        "generate",
        '<generate name="rows" source="{source}" distribution="ordered" count="2"/>',
        "data/entity/rows.ent.csv",
        "data/entity/row.ent.csv",
        2,
    ),
    "generate_json": _Reader(
        "generate",
        '<generate name="rows" source="{source}" distribution="ordered" count="2"/>',
        "data/entity/rows.json",
        "data/entity/row.json",
        2,
    ),
    "generate_fcw": _Reader(
        "generate",
        '<generate name="rows" source="{source}" distribution="ordered" count="2"/>',
        "data/entity/rows.fcw",
        "data/entity/row.fcw",
        2,
    ),
    "iterate": _Reader(
        "iterate",
        '<iterate name="rows" source="{source}" distribution="ordered" count="2"/>',
        "data/entity/rows.ent.csv",
        "data/entity/row.ent.csv",
        2,
    ),
    "key": _Reader(
        "key",
        '<generate name="rows" count="2"><key name="c" source="{source}"/></generate>',
        "data/weighting/codes.wgt.csv",
        "data/weighting/code.wgt.csv",
        3,
    ),
    "variable": _Reader(
        "variable",
        '<generate name="rows" count="2"><variable name="v" source="{source}" distribution="ordered" cyclic="true"/>'
        '<key name="c" script="v.code"/></generate>',
        "data/entity/rows.ent.csv",
        "data/entity/row.ent.csv",
        3,
    ),
    "setup_variable": _Reader(
        "variable",
        '<variable name="v" source="{source}"/><generate name="rows" count="2"><key name="c" script="v"/></generate>',
        "data/weighting/codes.wgt.csv",
        "data/weighting/code.wgt.csv",
        2,
    ),
    "nested_key": _Reader(
        "nestedKey",
        '<generate name="rows" count="1"><nestedKey name="items" type="list" source="{source}" count="2"/></generate>',
        "data/entity/rows.ent.csv",
        "data/entity/row.ent.csv",
        3,
    ),
}


def _data(root: Path) -> None:
    (root / "data" / "entity").mkdir(parents=True)
    (root / "data" / "weighting").mkdir(parents=True)
    (root / "data" / "entity" / "rows.ent.csv").write_text("code\nA\nB\n", encoding="utf-8")
    (root / "data" / "entity" / "rows.json").write_text('[{"code": "A"}, {"code": "B"}]', encoding="utf-8")
    (root / "data" / "entity" / "rows.fcw").write_text("# code[1]\nA\nB\n", encoding="utf-8")
    (root / "data" / "weighting" / "codes.wgt.csv").write_text("A|1\nB|1\n", encoding="utf-8")


def _project(root: Path, reader: str, source: str, *, in_step: bool) -> str:
    """Write the project files; return the entry XML. Each statement starts on line 2 of its file."""
    _data(root)
    template = _READERS[reader].template.format(source=source).replace("><", ">\n<")
    if in_step:
        (root / "model").mkdir()
        (root / "model" / "10_rows.xml").write_text(f"<setup>\n{template}\n</setup>\n", encoding="utf-8")
        entry = '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
    else:
        entry = f'<setup rngSeed="1">\n{template}\n</setup>\n'
    (root / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    return entry


def _lint(root: Path, entry: str):  # noqa: ANN202 - LintResult
    return create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))


def _dm402(root: Path, entry: str) -> list:
    return [item for item in _lint(root, entry).diagnostics if item.rule == "DM402"]


def _dry_run_i101(root: Path, entry: str):  # noqa: ANN202 - Diagnostic
    result = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).dry_run(
        RunRequest(xml=entry, descriptor_path=PROJECT_ENTRY_PATH)
    )
    assert not result.ok
    (diagnostic,) = [item for item in result.diagnostics if item.code is IssueCode.SOURCE_FILE_NOT_FOUND]
    assert str(root) not in diagnostic.model_dump_json()
    return diagnostic


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("reader", sorted(_READERS))
def test_lint_warns_about_a_missing_literal_source_at_its_step_and_line(
    tmp_path: Path, reader: str, in_step: bool
) -> None:
    case = _READERS[reader]
    entry = _project(tmp_path, reader, case.missing, in_step=in_step)
    result = _lint(tmp_path, entry)

    (finding,) = [item for item in result.diagnostics if item.rule == "DM402"]
    # Advisory: the static check must not refuse compile, dry-run or Build, whose run reports the located I101.
    assert result.ok
    assert finding.severity == "warning"
    assert finding.location is not None
    assert finding.location.file == ("model/10_rows.xml" if in_step else "datamimic.xml")
    assert finding.location.include_chain == (("datamimic.xml",) if in_step else ())
    assert (finding.location.element, finding.location.attribute) == (case.element, "source")
    assert finding.location.line == case.line


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("reader", sorted(_READERS))
def test_lint_is_silent_for_an_existing_source(tmp_path: Path, reader: str, in_step: bool) -> None:
    entry = _project(tmp_path, reader, _READERS[reader].existing, in_step=in_step)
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
    result = _lint(tmp_path, entry)
    # ok: the rules ran over a valid document, so the absence of DM402 is a finding, not a parse refusal.
    assert result.ok, result.diagnostics
    assert [item for item in result.diagnostics if item.rule == "DM402"] == []


def test_inline_lint_has_no_project_and_does_not_flag_a_file() -> None:
    result = lint_source('<setup><generate name="rows" source="data/entity/rows.ent.csv" count="1"/></setup>')
    assert [item.rule for item in result.diagnostics if item.rule == "DM402"] == []


def _cli_dm402(descriptor: Path) -> list[dict]:
    result = CliRunner().invoke(app, ["authoring", "lint", str(descriptor)])
    return [item for item in json.loads(result.stdout)["diagnostics"] if item["rule"] == "DM402"]


def test_a_step_linted_alone_resolves_its_sources_against_the_project(tmp_path: Path) -> None:
    """`authoring lint model/10_rows.xml` has the step's folder as its workspace; the sources resolve against the
    project directory above it, as they do when the entry runs the step."""
    _project(tmp_path, "key", _READERS["key"].existing, in_step=True)
    step = tmp_path / "model" / "10_rows.xml"
    assert _cli_dm402(step) == []

    step.write_text(step.read_text(encoding="utf-8").replace("codes.wgt.csv", "code.wgt.csv"), encoding="utf-8")
    (finding,) = _cli_dm402(step)
    assert (finding["location"]["file"], finding["location"]["line"]) == ("10_rows.xml", 3)


def test_a_descriptor_outside_a_project_gets_no_source_check(tmp_path: Path) -> None:
    descriptor = tmp_path / "model.xml"
    descriptor.write_text('<setup><generate name="rows" source="data/entity/row.ent.csv" count="1"/></setup>')
    assert _cli_dm402(descriptor) == []


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
@pytest.mark.parametrize("reader", sorted(_READERS))
def test_dry_run_names_the_missing_project_path_and_its_line(tmp_path: Path, reader: str, in_step: bool) -> None:
    case = _READERS[reader]
    entry = _project(tmp_path, reader, case.missing, in_step=in_step)

    diagnostic = _dry_run_i101(tmp_path, entry)

    assert diagnostic.message == f"Source file '{case.missing}' not found."
    step = "model/10_rows.xml" if in_step else "datamimic.xml"
    assert diagnostic.path == (("include", step) if in_step else ("descriptor", step)) + (case.element, "source")
    assert diagnostic.location is not None
    assert diagnostic.location.file == step
    assert diagnostic.location.include_chain == (("datamimic.xml",) if in_step else ())
    assert (diagnostic.location.element, diagnostic.location.attribute) == (case.element, "source")
    assert diagnostic.location.line == case.line


def test_a_two_level_include_chain_names_the_inner_step(tmp_path: Path) -> None:
    _data(tmp_path)
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "10_outer.xml").write_text(
        '<setup>\n<include uri="model/20_inner.xml"/>\n</setup>\n', encoding="utf-8"
    )
    (tmp_path / "model" / "20_inner.xml").write_text(
        '<setup>\n<generate name="rows" count="2">\n<key name="c" source="data/weighting/code.wgt.csv"/>\n'
        "</generate>\n</setup>\n",
        encoding="utf-8",
    )
    entry = '<setup rngSeed="1">\n<include uri="model/10_outer.xml"/>\n</setup>\n'
    (tmp_path / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    chain = ("datamimic.xml", "model/10_outer.xml")

    (finding,) = _dm402(tmp_path, entry)
    assert finding.location is not None
    assert (finding.location.file, finding.location.line, finding.location.include_chain) == (
        "model/20_inner.xml",
        3,
        chain,
    )

    diagnostic = _dry_run_i101(tmp_path, entry)
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.include_chain) == (
        "model/20_inner.xml",
        3,
        chain,
    )


def test_an_unseeded_multi_process_run_keeps_the_location_across_the_worker_boundary(tmp_path: Path) -> None:
    """Unseeded with numProcess: the parent reads the outer statement's sources before it starts the workers, but a
    nested <generate> runs in a spawned worker, so its key reads the file there and the error comes back pickled. The
    worker gets the parent's descriptor scopes, so the error still names the included step."""
    _data(tmp_path)
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "10_rows.xml").write_text(
        '<setup>\n<generate name="rows" count="8" numProcess="2">\n<key name="id" generator="IncrementGenerator"/>\n'
        '<generate name="lines" count="1">\n<key name="c" source="data/weighting/code.wgt.csv"/>\n'
        "</generate>\n</generate>\n</setup>\n",
        encoding="utf-8",
    )
    (tmp_path / PROJECT_ENTRY_PATH).write_text('<setup>\n<include uri="model/10_rows.xml"/>\n</setup>\n')

    with pytest.raises(MissingSourceError) as caught:
        DataMimicTest(test_dir=tmp_path, filename=PROJECT_ENTRY_PATH, capture_test_result=True).test_with_timer()

    error = caught.value
    assert error.build_reason == "Source file 'data/weighting/code.wgt.csv' not found."
    assert error.location is not None
    assert (error.location.element_tag, error.location.attribute, error.location.line) == ("key", "source", 5)
    assert error.location.descriptor_path == "model/10_rows.xml"
    assert error.location.include_chain == ("datamimic.xml",)


@pytest.mark.parametrize(
    ("source", "shown", "reason", "leaves", "lint_missing"),
    [
        ("data/entity/rows.ent.csv", "data/entity/rows.ent.csv", None, False, False),
        ("./data/entity/rows.ent.csv", "data/entity/rows.ent.csv", None, False, False),
        ("data\\entity\\rows.ent.csv", "data/entity/rows.ent.csv", None, False, None),
        # Behavior change: #858 reported only the basename and skipped lint for a home shorthand.
        ("~/rows.ent.csv", "~/rows.ent.csv", None, False, True),
        ("/home/user/rows.ent.csv", "rows.ent.csv", "an absolute path", True, False),
        ("C:\\Users\\user\\rows.ent.csv", "rows.ent.csv", "a drive or UNC path", True, False),
        ("C:rows.ent.csv", "rows.ent.csv", "a drive or UNC path", True, False),
        ("\\\\host\\share\\rows.ent.csv", "rows.ent.csv", "a drive or UNC path", True, False),
        ("../outside/rows.ent.csv", "rows.ent.csv", "a path that leaves the project with '..'", True, False),
        ("data/../../rows.ent.csv", "rows.ent.csv", "a path that leaves the project with '..'", True, False),
    ],
)
def test_source_report_predicates_agree_with_lint(
    tmp_path: Path, source: str, shown: str, reason: str | None, leaves: bool, lint_missing: bool | None
) -> None:
    """Reports, lint and the bounded read agree: only a lexical escape hides its path. A backslash separator is a
    literal file name on POSIX and a separator on Windows, so lint's file check is host-dependent for that row."""
    assert source_outside_reason(source) == reason
    assert source_leaves_project(source) is leaves
    assert shown_source_path(source) == shown

    entry = _project(tmp_path, "variable", source, in_step=True)
    findings = _dm402(tmp_path, entry)
    if lint_missing is not None:
        assert len(findings) == (1 if lint_missing else 0)

    if reason in ("an absolute path", "a drive or UNC path"):
        with (
            bounded_source_read_scope(),
            pytest.raises(SourceOutsideProjectError) as caught,
            located_source_read("key", line=4, source=source),
        ):
            raise MissingSourceError("x")
        assert caught.value.build_reason == f"Source '{shown}' is {reason}."
    else:
        with pytest.raises(MissingSourceError) as caught, located_source_read("key", line=4, source=source):
            raise MissingSourceError("x")
        assert caught.value.build_reason == f"Source file '{shown}' not found."
    assert caught.value.location is not None
    assert (caught.value.location.element_tag, caught.value.location.attribute, caught.value.location.line) == (
        "key",
        "source",
        4,
    )


def test_an_outside_source_is_not_refused_outside_bounded_execution() -> None:
    """The #859 refusal is bounded-only: a normal reader keeps the original filesystem error and its #858 location."""
    with (
        pytest.raises(MissingSourceError) as caught,
        located_source_read("generate", line=2, source="/outside/rows.ent.csv"),
    ):
        raise MissingSourceError("x")
    assert caught.value.build_reason == "Source file 'rows.ent.csv' not found."
    assert caught.value.location is not None
    assert (caught.value.location.element_tag, caught.value.location.attribute, caught.value.location.line) == (
        "generate",
        "source",
        2,
    )


def test_the_innermost_read_scope_names_the_statement() -> None:
    with (
        pytest.raises(MissingSourceError) as caught,
        located_source_read("generate", line=2, source="outer.ent.csv"),
        located_source_read("key", line=3, source="inner.wgt.csv"),
    ):
        raise MissingSourceError("x")
    assert caught.value.location is not None
    assert (caught.value.location.element_tag, caught.value.location.line) == ("key", 3)
    assert caught.value.build_reason == "Source file 'inner.wgt.csv' not found."


def test_the_read_scope_passes_a_frozen_domain_error_through_unchanged() -> None:
    error = invalid_locale_error("xx-XX", hint="h", path="p", request_hash="r")
    with pytest.raises(InvalidLocaleError) as caught, located_source_read("generate", line=2, source="rows.ent.csv"):
        raise error
    assert caught.value is error
