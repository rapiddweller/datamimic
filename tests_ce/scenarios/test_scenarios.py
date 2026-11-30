# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Run every scenario directory (README.md holds the contract). The projects are the test; this module only
copies, Builds, runs and compares."""

import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.coverage import CoverageGapKind
from datamimic_ce.authoring.domain.requests import (
    PROJECT_ENTRY_PATH,
    BuildResult,
    ReadyBuild,
    ReadyWithGapsBuild,
    RejectedBuild,
)
from datamimic_ce.errors.base import OperationError, TaskConfigError
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest
from tests_ce.authoring_project import matches_scenario_diagnostic

_ROOT = Path(__file__).resolve().parent


class Patch(BaseModel):
    """Replace one text in one file of the copied project. The text must occur exactly once."""

    model_config = ConfigDict(extra="forbid")

    file: StrictStr
    old: StrictStr
    new: StrictStr


class Negative(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StrictStr
    patch: Patch
    diagnostic: StrictStr
    expected: StrictStr | None = None
    # The catalog issue code, when the case specifies an exact identity.
    issue: StrictStr | None = None
    # A text that the remediation of the named diagnostic contains: the fix the agent reads.
    remediation: StrictStr | None = None
    # A text that the message of the named diagnostic contains: a runtime refusal can carry its fix in the message.
    message: StrictStr | None = None
    # A normal run of the variant must also stop, with an error that contains this text.
    run_error: StrictStr | None = None


class RunFailure(BaseModel):
    """A variant that only a normal run refuses: Build connects to no external system, so it cannot see the table."""

    model_config = ConfigDict(extra="forbid")

    name: StrictStr
    patch: Patch
    run_error: StrictStr


class Equivalent(BaseModel):
    """A second spelling of the project: Build is ready and a run gives the same rows as the project."""

    model_config = ConfigDict(extra="forbid")

    name: StrictStr
    patch: Patch


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: StrictStr
    proves: list[StrictStr]
    products: dict[StrictStr, StrictInt]
    # The coverage gaps that Build must report. Absent: Build is ready, with no open gap. A gap is declared only when
    # a fixture is read by a negative or an equivalent and not by the base project.
    gaps: list[CoverageGapKind] = []
    # Glob patterns, relative to the project, that a normal run must have exported. Absent: no export is checked.
    exports: list[StrictStr] = []
    negatives: list[Negative] = []
    run_failures: list[RunFailure] = []
    equivalents: list[Equivalent] = []


def _load(directory: Path) -> Scenario:
    return Scenario.model_validate_json((directory / "scenario.json").read_text(encoding="utf-8"))


_DIRECTORIES = sorted(path.parent for path in _ROOT.glob("*/scenario.json"))
_NEGATIVES = [(path, negative) for path in _DIRECTORIES for negative in _load(path).negatives]
_RUN_FAILURES = [(path, failure) for path in _DIRECTORIES for failure in _load(path).run_failures]
_EQUIVALENTS = [(path, equivalent) for path in _DIRECTORIES for equivalent in _load(path).equivalents]


def _copy(source: Path, destination: Path) -> Path:
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("scenario.json"))
    return destination


def _apply(patch: Patch, project: Path) -> None:
    target = (project / patch.file).resolve()
    assert target.is_relative_to(project.resolve()), f"{patch.file} must stay inside the project copy"
    text = target.read_text(encoding="utf-8")
    assert text.count(patch.old) == 1, f"{patch.file} must contain the old text exactly once"
    target.write_text(text.replace(patch.old, patch.new), encoding="utf-8")


def _assert_outcome(built: BuildResult, scenario: Scenario) -> None:
    """Ready, or ready_with_gaps with exactly the gaps that scenario.json declares; nothing else passes."""
    diagnostics = [(str(item.code), item.message) for item in built.diagnostics]
    assert isinstance(built, (ReadyBuild, ReadyWithGapsBuild)), diagnostics
    assert list(built.coverage.open_gaps) == scenario.gaps, diagnostics
    assert built.outcome == ("ready_with_gaps" if scenario.gaps else "ready"), diagnostics


def _build(project: Path) -> BuildResult:
    return create_authoring_application(project, descriptor_path=PROJECT_ENTRY_PATH).build()


def _run(project: Path) -> dict[str, list[object]]:
    engine = DataMimicTest(test_dir=project, filename=PROJECT_ENTRY_PATH, capture_test_result=True)
    engine.test_with_timer()
    return engine.capture_result() or {}


def test_unread_data_file_outside_output_is_still_reported_after_a_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _copy(_ROOT / "s54_export_after_run", tmp_path / "project")
    monkeypatch.chdir(project)
    (project / "data").mkdir()
    (project / "data" / "spare.csv").write_text("id\n1\n", encoding="utf-8")

    _run(project)
    built = _build(project)

    assert isinstance(built, ReadyWithGapsBuild)
    assert list(built.coverage.open_gaps) == [CoverageGapKind.UNREAD_DATA_FILES]
    assert [str(path) for path in built.coverage.unread_data_files] == ["data/spare.csv"]


def test_unread_note_in_a_custom_folder_names_docs_and_moving_it_there_clears_the_gap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#691: the remediation of the unread-file gap names the exempt `docs/` folder, and `docs/` is exempt."""
    project = _copy(_ROOT / "s54_export_after_run", tmp_path / "project")
    monkeypatch.chdir(project)
    (project / "evidence").mkdir()
    note = project / "evidence" / "note.csv"
    note.write_text("id\n1\n", encoding="utf-8")

    built = _build(project)

    assert isinstance(built, ReadyWithGapsBuild)
    gap = next(item for item in built.diagnostics if item.path == ("coverage", "unread_data_files"))
    assert gap.actual == ["evidence/note.csv"]
    assert gap.remediation is not None and "move it to docs/" in gap.remediation

    (project / "docs").mkdir()
    note.rename(project / "docs" / "note.csv")
    assert isinstance(_build(project), ReadyBuild)


def test_build_capture_equals_the_run_for_a_random_memstore_draw(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#689: a random draw seeds from the run's root stream. The bounded capture must consume that stream like the
    run, or Build proves rows that the run does not write."""
    project = _copy(_ROOT / "s57_random_memstore_draw", tmp_path / "project")
    monkeypatch.chdir(project)
    built = _build(project)
    assert isinstance(built, ReadyBuild | ReadyWithGapsBuild), [str(item.code) for item in built.diagnostics]
    captured = {item.name: [dict(row) for row in item.rows] for item in built.evidence}
    ran = _run(project)
    assert captured["payments"] == ran["payments"][: len(captured["payments"])]
    assert len(captured["payments"]) == 8, "the capture must hold every payment, or the comparison proves nothing"


def test_sqlite_build_readback_ignores_leftover_rows(tmp_path: Path) -> None:
    project = _copy(_ROOT / "s66_sqlite_build_readback", tmp_path / "project")
    database = project / "db" / "shop.db.sqlite"
    database.parent.mkdir()
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE customers (customer_id INTEGER PRIMARY KEY, name TEXT)")
        connection.execute("INSERT INTO customers VALUES (99, 'leftover')")
    before = database.read_bytes()

    built = _build(project)

    assert isinstance(built, ReadyBuild), built.diagnostics
    assert database.read_bytes() == before
    assert all(str(item.path) != "db/shop.db.sqlite" for item in built.artifact.files)


def test_sqlite_build_names_missing_external_table_in_existing_database(tmp_path: Path) -> None:
    directory = _ROOT / "s66_sqlite_build_readback"
    project = _copy(directory, tmp_path / "project")
    variant = next(case for case in _load(directory).negatives if case.name == "missing_external_source")
    _apply(variant.patch, project)
    database = project / "db" / "reference.sqlite"
    database.parent.mkdir()
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE another_table (id INTEGER PRIMARY KEY)")

    built = _build(project)

    assert isinstance(built, RejectedBuild)
    finding = next(
        item for item in built.diagnostics if matches_scenario_diagnostic(item, variant.diagnostic, variant.issue)
    )
    assert "reference.customers" in finding.message
    assert finding.remediation and "Provide the required table in a pre-existing source database" in finding.remediation


def test_errors_are_read_before_lint_hints_in_a_rejected_build(tmp_path: Path) -> None:
    """Behavior change (#486): before, the DM315 info hint led the diagnostics of a failed per-parent count."""
    directory = _ROOT / "s02_parent_child"
    project = _copy(directory, tmp_path / "project")
    variant = next(case for case in _load(directory).negatives if case.name == "wrong_orders_per_customer")
    _apply(variant.patch, project)

    built = _build(project)

    assert isinstance(built, RejectedBuild), built.diagnostics
    assert built.diagnostics[0].code == "per_parent_count"
    assert built.diagnostics[0].severity == "error"
    hint = next(item for item in built.diagnostics if item.rule == "DM315")
    assert hint.severity == "info"
    assert built.diagnostics.index(hint) > built.diagnostics.index(built.diagnostics[0])


@pytest.mark.parametrize(
    ("directory", "negative"),
    _NEGATIVES,
    ids=[f"{path.name}/{negative.name}" for path, negative in _NEGATIVES],
)
def test_negative_is_rejected_with_named_diagnostic(
    directory: Path, negative: Negative, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _copy(directory, tmp_path / "variant")
    _apply(negative.patch, project)
    rejected = _build(project)
    assert isinstance(rejected, RejectedBuild), "Build accepted a variant that must be rejected"
    findings = [
        item for item in rejected.diagnostics if matches_scenario_diagnostic(item, negative.diagnostic, negative.issue)
    ]
    assert findings, (
        f"expected {negative.issue or negative.diagnostic}, "
        f"Build reported {[(item.code, item.rule) for item in rejected.diagnostics]}"
    )
    if negative.expected is not None:
        named = [str(item.expected) for item in findings]
        assert negative.expected in named, f"expected {negative.expected!r}, Build reported {named}"
    if negative.remediation is not None:
        texts = [item.remediation for item in findings if item.remediation is not None]
        assert any(negative.remediation in text for text in texts), f"expected {negative.remediation!r} in {texts}"
    if negative.message is not None:
        position = re.fullmatch(r"script '([^']+)', line (\d+)\.", negative.message)
        if negative.diagnostic == "engine_warning" and position is not None:
            assert any(
                item.location is not None
                and (item.location.script_file, item.location.script_line) == (position[1], int(position[2]))
                for item in findings
            ), f"expected warning at {negative.message!r}"
        else:
            messages = [item.message for item in findings]
            assert any(negative.message in text for text in messages), f"expected {negative.message!r} in {messages}"
    if negative.run_error is not None:
        monkeypatch.chdir(project)
        with pytest.raises(TaskConfigError, match=re.escape(negative.run_error)):
            _run(project)


@pytest.mark.parametrize(
    ("directory", "failure"),
    _RUN_FAILURES,
    ids=[f"{path.name}/{failure.name}" for path, failure in _RUN_FAILURES],
)
def test_run_failure_is_refused_by_the_run(
    directory: Path, failure: RunFailure, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _copy(directory, tmp_path / "variant")
    _apply(failure.patch, project)
    monkeypatch.chdir(project)
    with pytest.raises(OperationError, match=re.escape(failure.run_error)):
        _run(project)


# Both quote styles; a separator other than the comma is not this guard's concern.
_COMMA_SEPARATOR = re.compile(r"""[sS]eparator\s*=\s*(["']),\1""")
_NAME = "a data file must be *.ent.csv or *.wgt.csv"
_WEIGHTING = "a *.wgt.csv file must sit in data/weighting/"
_ENTITY = "an *.ent.csv file must sit in data/entity/ or data/fixtures/"
_SEPARATOR = 'separator="," overrides the default pipe separator'
_PARAMETERS = "a *.properties file must sit in conf/"
_DATA_FOLDER = "a file in data/ must sit in data/entity/, data/weighting/ or data/fixtures/"
_STEP = "a step must be model/<nn>_<activity>.xml, or delivery/<nn>_<activity>.xml with nn 90 to 99"
_STEP_NAME = {("model",): re.compile(r"\d\d_"), ("delivery",): re.compile(r"9\d_")}


def _data_standard_findings(root: Path) -> list[str]:
    """plugins/datamimic/skills/generate-test-data/references/project-structure.md: checks the data file names and
    folders, the parameter folder, the step names and the comma separator. One finding per file: the first broken
    rule. <scenario>/output/ is what a local datamimic run writes, not project data."""
    found = []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root)
        if name.parts[1:2] == ("output",) or not path.is_file():
            continue
        folder = name.parent.parts[1:]
        step_name = _STEP_NAME.get(folder)
        if path.suffix == ".csv" and not path.name.endswith((".ent.csv", ".wgt.csv")):
            found.append(f"{name}: {_NAME}")
        elif path.suffix == ".csv" and ".wgt" in path.suffixes:  # x.wgt.ent.csv is a weighted entity file
            if folder != ("data", "weighting"):
                found.append(f"{name}: {_WEIGHTING}")
        elif path.suffix == ".csv" and folder not in {("data", "entity"), ("data", "fixtures")}:
            found.append(f"{name}: {_ENTITY}")
        elif path.suffix == ".properties" and folder != ("conf",):
            found.append(f"{name}: {_PARAMETERS}")
        elif folder[:1] == ("data",) and folder[1:2] not in {("entity",), ("weighting",), ("fixtures",)}:
            found.append(f"{name}: {_DATA_FOLDER}")
        elif path.suffix == ".xml" and _COMMA_SEPARATOR.search(path.read_text(encoding="utf-8")):
            found.append(f"{name}: {_SEPARATOR}")
        elif path.suffix == ".xml" and step_name is not None and not step_name.match(path.name):
            found.append(f"{name}: {_STEP}")
    return found


def test_scenario_data_follows_the_project_data_standard() -> None:
    found = _data_standard_findings(_ROOT)
    assert not found, "\n".join(found)


@pytest.mark.parametrize(
    ("file", "content", "reason"),
    [
        ("s99/data/entity/x.ent.csv", "id\n1\n", None),
        ("s99/data/fixtures/x.ent.csv", "id\n1\n", None),
        ("s99/data/weighting/x.wgt.csv", "a|1\n", None),
        ("s99/data/weighting/x.wgt.ent.csv", "id\n1\n", None),
        ("s99/output/x.csv", "a,b\n", None),
        ("README.md", "root file\n", None),
        ("s99/x.ent.csv", "id\n1\n", _ENTITY),
        ("s99/fixtures/x.ent.csv", "id\n1\n", _ENTITY),
        ("s99/data/entity/x.wgt.csv", "a|1\n", _WEIGHTING),
        ("s99/data/entity/x.wgt.ent.csv", "id\n1\n", _WEIGHTING),
        ("s99/x.csv", "a,b\n", _NAME),
        ("s99/data/output/x.csv", "a,b\n", _NAME),
        ("s99/datamimic.xml", '<setup defaultSeparator=","/>', _SEPARATOR),
        ("s99/datamimic.xml", "<setup><generate separator = ','/></setup>", _SEPARATOR),
        ("s99/conf/base.properties", "a=1\n", None),
        ("s99/data/entity/x.json", "[]\n", None),
        ("s99/model/10_x.xml", "<setup/>", None),
        ("s99/delivery/90_x.xml", "<setup/>", None),
        ("s99/delivery/99_x.xml", "<setup/>", None),
        ("s99/data/x.properties", "a=1\n", _PARAMETERS),
        ("s99/x.properties", "a=1\n", _PARAMETERS),
        ("s99/data/x.json", "[]\n", _DATA_FOLDER),
        ("s99/data/other/x.json", "[]\n", _DATA_FOLDER),
        ("s99/model/x.xml", "<setup/>", _STEP),
        ("s99/model/1_x.xml", "<setup/>", _STEP),
        ("s99/model/100_x.xml", "<setup/>", _STEP),
        ("s99/model/_x.xml", "<setup/>", _STEP),
        ("s99/model/ab_x.xml", "<setup/>", _STEP),
        ("s99/delivery/89_x.xml", "<setup/>", _STEP),
        ("s99/delivery/100_x.xml", "<setup/>", _STEP),
    ],
)
def test_data_standard_guard_names_the_one_broken_rule(
    file: str, content: str, reason: str | None, tmp_path: Path
) -> None:
    (tmp_path / file).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / file).write_text(content, encoding="utf-8")
    assert _data_standard_findings(tmp_path) == ([] if reason is None else [f"{Path(file)}: {reason}"])


@pytest.mark.parametrize(
    ("directory", "equivalent"),
    _EQUIVALENTS,
    ids=[f"{path.name}/{equivalent.name}" for path, equivalent in _EQUIVALENTS],
)
def test_equivalent_spelling_gives_the_same_rows(
    directory: Path, equivalent: Equivalent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = _copy(directory, tmp_path / "project")
    variant = _copy(directory, tmp_path / "variant")
    _apply(equivalent.patch, variant)
    built = _build(variant)
    _assert_outcome(built, _load(directory))

    monkeypatch.chdir(project)
    rows = _run(project)
    monkeypatch.chdir(variant)
    assert _run(variant) == rows, "the two spellings must give identical rows for the same seed"


@pytest.mark.parametrize("escape", ["absolute", "parent"])
def test_patch_outside_the_project_copy_is_refused(escape: str, tmp_path: Path) -> None:
    project = tmp_path / "variant"
    project.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("old", encoding="utf-8")
    file = str(outside) if escape == "absolute" else "../outside.txt"

    with pytest.raises(AssertionError, match="inside the project copy"):
        _apply(Patch(file=file, old="old", new="new"), project)
    assert outside.read_text(encoding="utf-8") == "old"


def test_readme_pseudonymization_model_is_the_s28_entry() -> None:
    # Python only: the check compares two file texts. README.md names s28 as the proof of its example.
    entry = (_ROOT / "s28_pseudonymize_source" / PROJECT_ENTRY_PATH).read_text(encoding="utf-8")
    assert entry.strip() in (_ROOT.parents[1] / "README.md").read_text(encoding="utf-8")
