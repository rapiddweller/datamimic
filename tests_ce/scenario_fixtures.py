# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Shared fixtures for CE scenarios, replay and transport tests."""

import shutil
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.domain.coverage import CoverageGapKind
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, BuildResult, ReadyBuild, ReadyWithGapsBuild
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

ROOT = Path(__file__).resolve().parent / "scenarios"
DIRECTORIES = sorted(path.parent for path in ROOT.glob("*/scenario.json"))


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


@cache
def load(directory: Path) -> Scenario:
    """Share the read-only source manifest. Apply variants only to project copies."""
    return Scenario.model_validate_json((directory / "scenario.json").read_bytes())


def copy_project(source: Path, destination: Path) -> Path:
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("scenario.json"))
    return destination


def apply_patch(patch: Patch, project: Path) -> None:
    target = (project / patch.file).resolve()
    assert target.is_relative_to(project.resolve()), f"{patch.file} must stay inside the project copy"
    text = target.read_text(encoding="utf-8")
    assert text.count(patch.old) == 1, f"{patch.file} must contain the old text exactly once"
    target.write_text(text.replace(patch.old, patch.new), encoding="utf-8")


def assert_outcome(built: BuildResult, scenario: Scenario) -> None:
    """Ready, or ready_with_gaps with exactly the gaps that scenario.json declares; nothing else passes."""
    diagnostics = [(str(item.code), item.message) for item in built.diagnostics]
    assert isinstance(built, (ReadyBuild, ReadyWithGapsBuild)), diagnostics
    assert list(built.coverage.open_gaps) == scenario.gaps, diagnostics
    assert built.outcome == ("ready_with_gaps" if scenario.gaps else "ready"), diagnostics


def build(project: Path) -> BuildResult:
    return create_authoring_application(project, descriptor_path=PROJECT_ENTRY_PATH).build()


def run(project: Path) -> dict[str, list[object]]:
    engine = DataMimicTest(test_dir=project, filename=PROJECT_ENTRY_PATH, capture_test_result=True)
    engine.test_with_timer()
    captured = engine.capture_result()
    assert captured is not None, "A run with capture enabled must return evidence"
    return captured
