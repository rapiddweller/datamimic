# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License.
# See LICENSE file for the full text of the license.

"""#859: a bounded refusal of an absolute or outside source names the reason, step, element, attribute and line.

Each descriptor below is written by ``_project``: the entry, an included step, an acceptance file and each of the
three source-bearing elements. The outside value classes are POSIX absolute, Windows drive, drive-relative, UNC, a
parent part and a parent part below a directory. The home shorthand is a separate class: nothing on the read path
expands it, so it is a project-relative directory and keeps #858's located I101 with its full path.
"""

from dataclasses import dataclass
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.requests import PROJECT_ACCEPTANCE_PATH, PROJECT_ENTRY_PATH, LintRequest, RunRequest
from datamimic_ce.errors import IssueCode, shown_source_path, source_leaves_project, source_outside_reason

_REMEDIATION = "Write the source relative to the project directory, without '..', or copy the file into the project."


@dataclass(frozen=True)
class _Reader:
    """An element, its line, and project-relative and outside file names for this source context."""

    template: str
    line: int
    valid: str
    outside_name: str


_READERS = {
    "generate": _Reader(
        '<generate name="rows" source="{source}" count="2"><key name="c" script="1"/></generate>',
        2,
        "data/entity/rows.ent.csv",
        "rows.ent.csv",
    ),
    "key": _Reader(
        '<generate name="rows" count="2"><key name="c" source="{source}"/></generate>',
        3,
        "data/weighting/codes.wgt.csv",
        "rows.wgt.csv",
    ),
    "variable": _Reader(
        '<generate name="rows" count="2"><variable name="v" source="{source}" distribution="ordered" cyclic="true"/>'
        '<key name="c" script="v.code"/></generate>',
        3,
        "data/entity/rows.ent.csv",
        "rows.ent.csv",
    ),
}

_OUTSIDE = [
    ("posix_absolute", "/outside/{name}", "an absolute path"),
    ("drive", "C:\\outside\\{name}", "a drive or UNC path"),
    ("unc", "\\\\host\\share\\{name}", "a drive or UNC path"),
    ("parent", "../outside/{name}", "a path that leaves the project with '..'"),
    ("parent_after_directory", "data/../../{name}", "a path that leaves the project with '..'"),
]

# The one reportable predicate, lint, the bounded preflight and the runtime reader must agree on every form. The
# drive-relative form is a drive on Windows and a literal relative name on POSIX; both refuse it before the read.
_FORMS = [
    ("posix_absolute", "/outside/rows.ent.csv", "an absolute path", "rows.ent.csv", True),
    ("drive", "C:\\outside\\rows.ent.csv", "a drive or UNC path", "rows.ent.csv", True),
    ("drive_relative", "C:rows.ent.csv", "a drive or UNC path", "rows.ent.csv", True),
    ("unc", "\\\\host\\share\\rows.ent.csv", "a drive or UNC path", "rows.ent.csv", True),
    ("home", "~/rows.ent.csv", None, "~/rows.ent.csv", False),
    ("parent", "../outside/rows.ent.csv", "a path that leaves the project with '..'", "rows.ent.csv", True),
    (
        "parent_after_directory",
        "data/../../rows.ent.csv",
        "a path that leaves the project with '..'",
        "rows.ent.csv",
        True,
    ),
    ("valid_relative", "data/entity/missing.ent.csv", None, "data/entity/missing.ent.csv", False),
]


def _project(root: Path, reader: str, source: str, *, in_step: bool) -> str:
    """Write one descriptor; a step holds the reading element and the entry includes it."""
    (root / "data" / "entity").mkdir(parents=True)
    (root / "data" / "weighting").mkdir(parents=True)
    (root / "data" / "entity" / "rows.ent.csv").write_text("code\nA\nB\n", encoding="utf-8")
    (root / "data" / "weighting" / "codes.wgt.csv").write_text("A|1\nB|1\n", encoding="utf-8")
    element = _READERS[reader].template.format(source=source).replace("><", ">\n<")
    if in_step:
        (root / "model").mkdir()
        (root / "model" / "10_rows.xml").write_text(f"<setup>\n{element}\n</setup>\n", encoding="utf-8")
        entry = '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
    else:
        entry = f'<setup rngSeed="1">\n{element}\n</setup>\n'
    (root / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    (root / "acceptance").mkdir(exist_ok=True)
    (root / PROJECT_ACCEPTANCE_PATH).write_text(
        '{"version": "5.0", "expectations": [{"kind": "exact_count", '
        '"subject": {"kind": "product", "product": "rows"}, "count": 2}]}',
        encoding="utf-8",
    )
    return entry


def _contained_parent_project(root: Path, *, in_step: bool, with_source: bool) -> str:
    """Write `data/../rows.ent.csv`, which resolves back inside the entry descriptor's directory."""
    (root / "data").mkdir(exist_ok=True)
    if with_source:
        (root / "rows.ent.csv").write_text("code\nA\nB\n", encoding="utf-8")
    element = (
        '<generate name="rows" source="data/../rows.ent.csv" distribution="ordered">\n'
        '<key name="c" script="1"/>\n</generate>'
    )
    if in_step:
        (root / "model").mkdir(exist_ok=True)
        (root / "model" / "10_rows.xml").write_text(f"<setup>\n{element}\n</setup>\n", encoding="utf-8")
        entry = '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
    else:
        entry = f'<setup rngSeed="1">\n{element}\n</setup>\n'
    (root / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")
    (root / "acceptance").mkdir(exist_ok=True)
    (root / PROJECT_ACCEPTANCE_PATH).write_text(
        '{"version": "5.0", "expectations": [{"kind": "exact_count", '
        '"subject": {"kind": "product", "product": "rows"}, "count": 2}]}',
        encoding="utf-8",
    )
    return entry


def _dry_run(root: Path, entry: str):  # noqa: ANN202 - RunResult
    return create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).dry_run(
        RunRequest(xml=entry, descriptor_path=PROJECT_ENTRY_PATH)
    )


def _only_refusal(root: Path, diagnostics) -> object:  # noqa: ANN202 - Diagnostic
    (found,) = [item for item in diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED]
    assert all(item.message != "Bounded CE execution failed." for item in diagnostics)
    assert str(root) not in found.model_dump_json()
    return found


def _refusal(root: Path, entry: str) -> object:  # noqa: ANN202 - Diagnostic
    result = _dry_run(root, entry)
    assert not result.ok
    return _only_refusal(root, result.diagnostics)


def _expected(reader: str, in_step: bool) -> tuple[str, str, tuple[str, ...]]:
    step = "model/10_rows.xml" if in_step else "datamimic.xml"
    chain = ("datamimic.xml",) if in_step else ()
    return step, reader, chain


@pytest.mark.parametrize(
    ("case", "source", "reason", "shown", "leaves"),
    _FORMS,
    ids=[item[0] for item in _FORMS],
)
def test_predicates_lint_and_bounded_execution_agree(
    tmp_path: Path, case: str, source: str, reason: str | None, shown: str, leaves: bool
) -> None:
    """One lexical predicate drives reports and lint; containment adds the resolved path check. Both the preflight
    and the reader scope use it, and the runtime result agrees for an included step on every host."""
    entry = _project(tmp_path, "generate", source, in_step=True)
    assert source_outside_reason(source) == reason
    assert source_leaves_project(source) is leaves
    assert shown_source_path(source) == shown

    lint = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))
    findings = [item for item in lint.diagnostics if item.rule == "DM402"]
    assert len(findings) == (0 if leaves else 1)

    result = _dry_run(tmp_path, entry)
    if leaves:
        diagnostic = _only_refusal(tmp_path, result.diagnostics)
        assert diagnostic.message == f"Source '{shown}' is {reason}."
    else:
        (diagnostic,) = [item for item in result.diagnostics if item.code is IssueCode.SOURCE_FILE_NOT_FOUND]
        assert diagnostic.message == f"Source file '{shown}' not found."
    assert diagnostic.location is not None
    assert diagnostic.location.file == "model/10_rows.xml"


@pytest.mark.parametrize(("case", "pattern", "reason"), _OUTSIDE, ids=[item[0] for item in _OUTSIDE])
@pytest.mark.parametrize("reader", sorted(_READERS))
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_outside_source_is_located_and_names_only_the_basename(
    tmp_path: Path, case: str, pattern: str, reader: str, reason: str, in_step: bool
) -> None:
    shown = _READERS[reader].outside_name
    source = pattern.format(name=shown)
    entry = _project(tmp_path, reader, source, in_step=in_step)
    diagnostic = _refusal(tmp_path, entry)
    step, element, chain = _expected(reader, in_step)

    assert diagnostic.message == f"Source '{shown}' is {reason}."
    assert diagnostic.remediation == _REMEDIATION
    assert source not in diagnostic.message
    assert "/" not in diagnostic.message and "\\" not in diagnostic.message
    assert diagnostic.path == (("include", step) if in_step else ("descriptor", step)) + (element, "source")
    assert diagnostic.location is not None
    assert diagnostic.location.file == step
    assert diagnostic.location.include_chain == chain
    assert (diagnostic.location.element, diagnostic.location.attribute, diagnostic.location.line) == (
        element,
        "source",
        _READERS[reader].line,
    )


@pytest.mark.parametrize("reader", sorted(_READERS))
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_valid_project_relative_source_is_not_refused(tmp_path: Path, reader: str, in_step: bool) -> None:
    """Negative control: the same elements and placement with an inside path still execute and capture rows."""
    entry = _project(tmp_path, reader, _READERS[reader].valid, in_step=in_step)
    result = _dry_run(tmp_path, entry)

    assert result.ok, result.diagnostics
    assert [item.code for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []


def test_a_contained_parent_path_keeps_the_conservative_report_display() -> None:
    """Lint and reports stay conservative: lexical `..` still hides the host value even when containment reads it."""
    assert source_outside_reason("data/../rows.ent.csv") == "a path that leaves the project with '..'"
    assert source_leaves_project("data/../rows.ent.csv") is True
    assert shown_source_path("data/../rows.ent.csv") == "rows.ent.csv"


@pytest.mark.parametrize("runner", ["dry_run", "build"], ids=["dry_run", "build"])
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_contained_parent_source_is_read_and_proves_rows(tmp_path: Path, runner: str, in_step: bool) -> None:
    """Negative control at 13f19d5e: lexical `..` in the entry wrongly refused a source that resolves inside."""
    entry = _contained_parent_project(tmp_path, in_step=in_step, with_source=True)
    application = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH)
    if runner == "dry_run":
        result = application.dry_run(RunRequest(xml=entry, descriptor_path=PROJECT_ENTRY_PATH))
        assert result.ok, result.diagnostics
        products = result.products
    else:
        result = application.build()
        assert result.outcome == "ready", result.diagnostics
        products = result.evidence

    (rows,) = [product for product in products if product.name == "rows"]
    assert rows.count == 2
    assert [dict(row) for row in rows.rows] == [{"code": "A", "c": 1}, {"code": "B", "c": 1}]
    assert [
        item.code for item in getattr(result, "diagnostics", ()) if item.code is IssueCode.PARSER_VALIDATION_FAILED
    ] == []


@pytest.mark.parametrize("runner", ["dry_run", "build"], ids=["dry_run", "build"])
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_missing_contained_parent_source_has_a_located_i101(tmp_path: Path, runner: str, in_step: bool) -> None:
    """The read follows containment, while the report keeps #858's conservative basename for lexical `..`."""
    entry = _contained_parent_project(tmp_path, in_step=in_step, with_source=False)
    application = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH)
    if runner == "dry_run":
        result = application.dry_run(RunRequest(xml=entry, descriptor_path=PROJECT_ENTRY_PATH))
        assert not result.ok
        diagnostics = result.diagnostics
    else:
        result = application.build()
        assert result.outcome == "rejected"
        diagnostics = result.diagnostics

    (diagnostic,) = [item for item in diagnostics if item.code is IssueCode.SOURCE_FILE_NOT_FOUND]
    assert diagnostic.message == "Source file 'rows.ent.csv' not found."
    assert [item.code for item in diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.include_chain) == (
        "model/10_rows.xml" if in_step else "datamimic.xml",
        2,
        ("datamimic.xml",) if in_step else (),
    )
    assert (diagnostic.location.element, diagnostic.location.attribute) == ("generate", "source")


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_home_shorthand_keeps_the_located_missing_file_result(tmp_path: Path, in_step: bool) -> None:
    """Behavior change: `~` is a literal project-relative directory, so reports keep its path instead of the
    basename."""
    source = "~/rows.ent.csv"
    entry = _project(tmp_path, "generate", source, in_step=in_step)
    result = _dry_run(tmp_path, entry)

    assert not result.ok
    (diagnostic,) = [item for item in result.diagnostics if item.code is IssueCode.SOURCE_FILE_NOT_FOUND]
    assert diagnostic.message == "Source file '~/rows.ent.csv' not found."
    assert [item.code for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []
    assert diagnostic.location is not None
    assert diagnostic.location.file == ("model/10_rows.xml" if in_step else "datamimic.xml")


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_build_reports_the_same_located_refusal(tmp_path: Path, in_step: bool) -> None:
    """Build reads the same bounded executor, so its rejection carries the located reason too."""
    source = "../outside/rows.ent.csv"
    _project(tmp_path, "generate", source, in_step=in_step)
    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).build()

    assert result.outcome == "rejected"
    diagnostic = _only_refusal(tmp_path, result.diagnostics)
    step, element, chain = _expected("generate", in_step)
    assert diagnostic.message == "Source 'rows.ent.csv' is a path that leaves the project with '..'."
    assert diagnostic.remediation == _REMEDIATION
    assert diagnostic.path == (("include", step) if in_step else ("descriptor", step)) + (element, "source")
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.include_chain) == (
        step,
        2,
        chain,
    )


@pytest.mark.parametrize(("case", "pattern", "reason"), _OUTSIDE, ids=[item[0] for item in _OUTSIDE])
def test_a_two_level_include_chain_names_the_inner_step(tmp_path: Path, case: str, pattern: str, reason: str) -> None:
    (tmp_path / "data" / "entity").mkdir(parents=True)
    (tmp_path / "data" / "entity" / "rows.ent.csv").write_text("code\nA\nB\n", encoding="utf-8")
    (tmp_path / "model").mkdir()
    (tmp_path / "model" / "10_outer.xml").write_text(
        '<setup>\n<include uri="model/20_inner.xml"/>\n</setup>\n', encoding="utf-8"
    )
    source = pattern.format(name="rows.ent.csv")
    (tmp_path / "model" / "20_inner.xml").write_text(
        f'<setup>\n<generate name="rows" source="{source}" count="2">\n'
        '<key name="c" script="1"/>\n</generate>\n</setup>\n',
        encoding="utf-8",
    )
    entry = '<setup rngSeed="1">\n<include uri="model/10_outer.xml"/>\n</setup>\n'
    (tmp_path / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8")

    diagnostic = _refusal(tmp_path, entry)
    assert diagnostic.message == f"Source 'rows.ent.csv' is {reason}."
    assert diagnostic.path == ("include", "model/20_inner.xml", "generate", "source")
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.include_chain) == (
        "model/20_inner.xml",
        2,
        ("datamimic.xml", "model/10_outer.xml"),
    )
