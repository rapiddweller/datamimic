# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Found package metadata without a version gives "unknown", never a failed record or artifact.

A setuptools build (``uv build``) in a checkout that is on sys.path rewrites ``datamimic_ce.egg-info``
there. While its PKG-INFO is empty, ``importlib.metadata.version("datamimic_ce")`` returns None, and a
project run that had already ended failed to write its record with a pydantic error.
"""

import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path
from types import SimpleNamespace

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters import project_runner
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.project_run import ProjectRunRecord
from datamimic_ce.authoring.domain.requests import (
    PROJECT_ENTRY_PATH,
    DecompileDocumentRequest,
    ReadyBuild,
    ReadyDecompileDocument,
)

FIXTURE = Path(__file__).parent / "project_run" / "customers"
XML = '<setup rngSeed="7"><generate name="cities" count="2"><key name="code" constant="x"/></generate></setup>'


def _version_or_missing() -> str | None:
    try:
        return metadata.version("datamimic_ce")
    except KeyError:  # newer importlib raises instead of returning None
        return None


@pytest.fixture
def versionless_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The state a build leaves while it rewrites egg-info: the distribution is found, PKG-INFO is empty."""
    shadow = tmp_path / "checkout"
    (shadow / "datamimic_ce.egg-info").mkdir(parents=True)
    (shadow / "datamimic_ce.egg-info" / "PKG-INFO").write_bytes(b"")
    monkeypatch.syspath_prepend(str(shadow))
    assert _version_or_missing() is None  # the mechanism, not a stub


@pytest.fixture
def missing_distribution(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> metadata.Distribution:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)


def _run_record(root: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectRunRecord:
    real_popen = subprocess.Popen

    def run_script(command, **kwargs):
        return real_popen([sys.executable, "-c", "print('ok')"], **kwargs)

    monkeypatch.setattr(
        project_runner,
        "subprocess",
        SimpleNamespace(
            Popen=run_script,
            DEVNULL=subprocess.DEVNULL,
            STDOUT=subprocess.STDOUT,
            TimeoutExpired=subprocess.TimeoutExpired,
        ),
    )
    run = project_runner.CeProjectRunner(AuthoringWorkspaceContext(root, PROJECT_ENTRY_PATH)).run((), 60)
    assert run.exit_code == 0 and run.record_path is not None
    return ProjectRunRecord.model_validate_json((root / run.record_path / "run.json").read_text(encoding="utf-8"))


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "customers"
    shutil.copytree(FIXTURE, root)
    return root


def _decompiled_version() -> str:
    result = create_authoring_application().decompile_document(DecompileDocumentRequest(xml=XML))
    assert isinstance(result, ReadyDecompileDocument), result
    return result.ce_version


@pytest.mark.parametrize("state", ["versionless_metadata", "missing_distribution"])
def test_a_run_record_names_an_unknown_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest, state: str
) -> None:
    root = _project(tmp_path)
    request.getfixturevalue(state)

    assert _run_record(root, monkeypatch).ce_version == "unknown"


@pytest.mark.parametrize("state", ["versionless_metadata", "missing_distribution"])
def test_build_decompile_and_version_name_an_unknown_version(
    tmp_path: Path, request: pytest.FixtureRequest, state: str
) -> None:
    root = _project(tmp_path)
    request.getfixturevalue(state)

    built = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).build()

    assert isinstance(built, ReadyBuild), [str(item.code) for item in built.diagnostics]
    assert built.artifact.ce_version == "unknown"
    assert _decompiled_version() == "unknown"
    assert create_authoring_application().version().ce_version == "unknown"


def test_installed_metadata_still_names_its_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: with readable metadata every result carries the real version, not the fallback."""
    installed = metadata.version("datamimic_ce")
    assert installed and installed != "unknown"
    root = _project(tmp_path)

    built = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).build()

    assert isinstance(built, ReadyBuild) and built.artifact.ce_version == installed
    assert _decompiled_version() == installed
    assert create_authoring_application().version().ce_version == installed
    assert _run_record(root, monkeypatch).ce_version == installed
