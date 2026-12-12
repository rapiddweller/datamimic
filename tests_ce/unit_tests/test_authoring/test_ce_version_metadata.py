# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Found package metadata without a version gives "unknown", never a failed record or artifact.

A setuptools build (``uv build``) in a checkout that is on sys.path rewrites ``datamimic_ce.egg-info``
there. While its PKG-INFO is empty, ``importlib.metadata.version("datamimic_ce")`` returns None, and a
project run that had already ended failed to write its record with a pydantic error.
"""

import json
import platform
import shutil
import subprocess
import sys
from importlib import metadata
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters import project_runner
from datamimic_ce.authoring.adapters.dm_json_codec import CeDmJsonCodec
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.application import use_cases
from datamimic_ce.authoring.domain.project_run import ProjectRunRecord
from datamimic_ce.authoring.domain.requests import (
    PROJECT_ENTRY_PATH,
    CompileDocumentRequest,
    DecompileDocumentRequest,
    ReadyBuild,
    ReadyDecompileDocument,
)

FIXTURE = Path(__file__).parent / "project_run" / "customers"
XML = '<setup rngSeed="7"><generate name="cities" count="2"><key name="code" constant="x"/></generate></setup>'


@pytest.fixture
def versionless_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The state a build leaves while it rewrites egg-info: the distribution is found, PKG-INFO is empty."""
    shadow = tmp_path / "checkout"
    (shadow / "datamimic_ce.egg-info").mkdir(parents=True)
    (shadow / "datamimic_ce.egg-info" / "PKG-INFO").write_bytes(b"")
    monkeypatch.syspath_prepend(str(shadow))
    assert metadata.version("datamimic_ce") is None  # the mechanism, not a stub


@pytest.fixture
def missing_distribution(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(name: str) -> metadata.Distribution:
        raise metadata.PackageNotFoundError(name)

    monkeypatch.setattr(metadata, "distribution", missing)


def _run_record(root: Path, monkeypatch: pytest.MonkeyPatch, source_commit: str | None = None) -> ProjectRunRecord:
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
    run = project_runner.CeProjectRunner(AuthoringWorkspaceContext(root, PROJECT_ENTRY_PATH)).run(
        (), 60, source_commit=source_commit
    )
    assert run.exit_code == 0 and run.record_path is not None
    return ProjectRunRecord.model_validate_json((root / run.record_path / "run.json").read_text(encoding="utf-8"))


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "customers"
    shutil.copytree(FIXTURE, root)
    return root


def _decompiled() -> ReadyDecompileDocument:
    result = create_authoring_application().decompile_document(DecompileDocumentRequest(xml=XML))
    assert isinstance(result, ReadyDecompileDocument), result
    return result


@pytest.mark.parametrize("state", ["versionless_metadata", "missing_distribution"])
def test_a_run_record_names_an_unknown_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest, state: str
) -> None:
    root = _project(tmp_path)
    request.getfixturevalue(state)

    record = _run_record(root, monkeypatch)
    assert record.ce_version == "unknown"
    assert record.python_version == platform.python_version()
    assert record.commit is None


@pytest.mark.parametrize("state", ["versionless_metadata", "missing_distribution"])
def test_build_decompile_and_version_name_an_unknown_version(
    tmp_path: Path, request: pytest.FixtureRequest, state: str
) -> None:
    root = _project(tmp_path)
    request.getfixturevalue(state)

    built = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).build()
    decompiled = _decompiled()
    reported = create_authoring_application().version()

    assert isinstance(built, ReadyBuild), [str(item.code) for item in built.diagnostics]
    for artifact in (built.artifact, decompiled):
        assert artifact.ce_version == "unknown"
        assert artifact.python_version == platform.python_version()
        assert artifact.commit is None
    assert reported.ce_version == "unknown"
    assert reported.python_version == platform.python_version()
    assert reported.commit is None


def test_installed_metadata_still_names_its_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Negative control: with readable metadata every result carries the real version, not the fallback."""
    installed = metadata.version("datamimic_ce")
    assert installed and installed != "unknown"
    root = _project(tmp_path)

    built = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH).build()
    decompiled = _decompiled()
    reported = create_authoring_application().version()
    record = _run_record(root, monkeypatch)

    assert isinstance(built, ReadyBuild) and built.artifact.ce_version == installed
    assert decompiled.ce_version == installed
    assert reported.ce_version == installed
    assert record.ce_version == installed
    for artifact in (built.artifact, decompiled, reported, record):
        assert artifact.python_version == platform.python_version()
        assert "commit" in artifact.model_dump()


def test_a_git_commit_reaches_every_artifact_and_the_run_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one provenance helper feeds the version tool, compile, decompile, Build and the run record."""
    commit = "0123456789abcdef0123456789abcdef01234567"

    class _DirectUrlFile:
        name = "direct_url.json"

        def locate(self) -> "_DirectUrlFile":
            return self

        def open(self, mode: str) -> BytesIO:
            assert mode == "rb"
            return BytesIO(json.dumps({"vcs_info": {"vcs": "git", "commit_id": commit}}).encode("utf-8"))

    class _GitDistribution:
        version = "9.9.9-git"

        def __init__(self) -> None:
            self.files = (_DirectUrlFile(),)

    monkeypatch.setattr(metadata, "distribution", lambda name: _GitDistribution())
    monkeypatch.setattr(use_cases, "open", lambda location, mode: location.open(mode), raising=False)
    root = _project(tmp_path)
    application = create_authoring_application(root, descriptor_path=PROJECT_ENTRY_PATH)
    built = application.build()
    compiled = create_authoring_application().compile_document(
        CompileDocumentRequest(document=CeDmJsonCodec().decompile(XML))
    )
    assert isinstance(built, ReadyBuild), [str(item.code) for item in built.diagnostics]
    assert compiled.outcome == "ready"
    decompiled = _decompiled()
    reported = create_authoring_application().version()
    record = _run_record(root, monkeypatch, source_commit=reported.commit)

    for artifact in (built.artifact, compiled.artifact, decompiled, reported, record):
        assert artifact.ce_version == "9.9.9-git"
        assert artifact.python_version == platform.python_version()
        assert artifact.commit == commit
