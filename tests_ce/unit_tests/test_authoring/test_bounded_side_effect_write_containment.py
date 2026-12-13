# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#869: bounded runs with side effects confine file writes to the private copy.

Declared file targets are checked after resolution; writes that no attribute names are refused by the child's
narrow audit hook. Network database, MongoDB and Kafka-like clients remain allowed.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters import bounded_executor
from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
from datamimic_ce.authoring.adapters.workspace import _normalise_windows_target, file_target_check
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, BoundedExecutionRequest, RunRequest
from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms
from datamimic_ce.engine.io.clients.rdbms_client import RdbmsClient
from datamimic_ce.engine.io.connection_config.rdbms_connection_config import RdbmsConnectionConfig
from datamimic_ce.errors import (
    IssueCode,
    SourceOutsideProjectError,
    file_target_scope,
    outside_target_project_error,
    outside_write_error,
)

_MODELS = Path(__file__).parent / "bounded_write_models"
# A script write reaches the audit hook only when the target's parent exists; each host path below is absolute and
# outside the workspace, including the Windows device path that names a UNC/drive form without needing a real share.
_SCRIPT_OUTSIDE = [
    pytest.param(
        "posix_absolute",
        lambda root: str(root / "outside.csv"),
        "an absolute path",
        marks=pytest.mark.skipif(os.name == "nt", reason="POSIX absolute path is exercised on POSIX"),
        id="posix_absolute",
    ),
    pytest.param(
        "drive",
        lambda root: str(root / "outside.csv"),
        "a drive or UNC path",
        marks=pytest.mark.skipif(os.name != "nt", reason="drive path is exercised on Windows"),
        id="drive",
    ),
    pytest.param(
        "unc",
        lambda root: "\\\\?\\" + str(root / "outside.csv"),
        "a drive or UNC path",
        marks=pytest.mark.skipif(os.name != "nt", reason="UNC device path is exercised on Windows"),
        id="unc",
    ),
    pytest.param(
        "parent",
        lambda root: "../../outside.csv",
        "a path that leaves the project with '..'",
        id="parent",
    ),
]
# Declared targets are refused before any write: host-path syntax needs no reachable parent directory.
_TARGET_OUTSIDE = [
    ("posix_absolute", "/outside/outside.csv", "an absolute path"),
    ("drive", "C:\\outside\\outside.csv", "a drive or UNC path"),
    ("unc", "\\\\host\\share\\outside.csv", "a drive or UNC path"),
    ("parent", "../../outside.csv", "a path that leaves the project with '..'"),
]


def _fixture(kind: str, name: str) -> str:
    return (_MODELS / kind / f"{name}.xml").read_text(encoding="utf-8")


def _project(workspace: Path, element: str, *, in_step: bool) -> str:
    workspace.mkdir(parents=True, exist_ok=True)
    if in_step:
        (workspace / "model").mkdir(exist_ok=True)
        (workspace / "model" / "10_rows.xml").write_text(f"<setup>\n{element}\n</setup>\n", encoding="utf-8")
        return '<setup rngSeed="1">\n<include uri="model/10_rows.xml"/>\n</setup>\n'
    return f'<setup rngSeed="1">\n{element}\n</setup>\n'


def _run(workspace: Path, xml: str, *, allow_side_effects: bool = True):  # noqa: ANN202 - run result
    descriptor_path = PurePosixPath(PROJECT_ENTRY_PATH)
    return create_authoring_application(workspace, descriptor_path=descriptor_path).run(
        RunRequest(xml=xml, descriptor_path=descriptor_path, allow_side_effects=allow_side_effects)
    )


def _refusal(result) -> object:  # noqa: ANN001 - execution evidence
    (found,) = [item for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED]
    return found


def _expected(in_step: bool, element: str, attribute: str) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    step = "model/10_rows.xml" if in_step else "datamimic.xml"
    chain = ("datamimic.xml",) if in_step else ()
    return step, chain, (("include", step) if in_step else ("descriptor", step)) + (element, attribute)


def _assert_located(diagnostic, in_step: bool, element: str, attribute: str, value: str, reason: str) -> None:  # noqa: ANN001
    assert diagnostic.message == f"File target 'outside.csv' is {reason}."
    assert value not in diagnostic.message
    assert "/" not in diagnostic.message and "\\" not in diagnostic.message
    step, chain, path = _expected(in_step, element, attribute)
    assert diagnostic.path[:2] == path[:2]
    assert diagnostic.path[-1] == attribute  # lint inserts a line segment; the runtime path does not
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.include_chain) == (step, chain)
    assert (diagnostic.location.element, diagnostic.location.attribute, diagnostic.location.line) == (
        element,
        attribute,
        2,
    )


@pytest.mark.parametrize(("case", "value_of", "reason"), _SCRIPT_OUTSIDE)
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_outside_script_write_is_located_and_names_only_the_basename(
    tmp_path: Path,
    case: str,
    value_of,
    reason: str,
    in_step: bool,  # noqa: ANN001 - path factory
) -> None:
    workspace = tmp_path / "workspace"
    value = value_of(tmp_path)
    element = _fixture("refused", case).replace("@OUTSIDE@", repr(value))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    assert not result.ok, result.diagnostics
    _assert_located(_refusal(result), in_step, "key", "script", value, reason)
    assert not (tmp_path / "outside.csv").exists()


@pytest.mark.skipif(os.name != "posix", reason="os.open dir_fd is POSIX only")
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_relative_open_with_an_outside_directory_descriptor_is_refused(tmp_path: Path, in_step: bool) -> None:
    """A relative os.open target beside dir_fd resolves against the descriptor, not the child's own directory."""
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    element = _fixture("refused", "dir_fd_open").replace("@OUTSIDE_DIR@", repr(str(outside)))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    assert not result.ok, result.diagnostics
    _assert_located(
        _refusal(result),
        in_step,
        "execute",
        "script",
        str(outside),
        "a path that resolves outside the private bounded workspace",
    )
    assert not (outside / "outside.csv").exists()


@pytest.mark.parametrize(("case", "value", "reason"), _TARGET_OUTSIDE, ids=[item[0] for item in _TARGET_OUTSIDE])
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_outside_declared_export_target_is_located_before_normalization(
    tmp_path: Path, case: str, value: str, reason: str, in_step: bool
) -> None:
    workspace = tmp_path / "workspace"
    element = _fixture("refused", "export_uri").replace("@OUTSIDE@", value)
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    assert not result.ok, result.diagnostics
    _assert_located(_refusal(result), in_step, "generate", "exportUri", value, reason)
    assert not (tmp_path / "outside.csv").exists()


@pytest.mark.parametrize(("case", "value", "reason"), _TARGET_OUTSIDE, ids=[item[0] for item in _TARGET_OUTSIDE])
@pytest.mark.parametrize("include", [False, True], ids=["entry", "property_selected_step"])
def test_property_resolved_export_target_is_located_before_normalization(
    tmp_path: Path, case: str, value: str, reason: str, include: bool
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "targets.properties").write_text(f"step=model/10_rows.xml\nprefix={value}\n", encoding="utf-8")
    element = _fixture("refused", "export_uri").replace("@OUTSIDE@", "{prefix}")
    xml = _project(workspace, element, in_step=include)
    xml = xml.replace(">\n", '>\n<include uri="targets.properties"/>\n', 1)
    if include:
        xml = xml.replace('uri="model/10_rows.xml"', 'uri="{step}"')
    result = _run(workspace, xml)

    assert not result.ok, result.diagnostics
    if include:
        _assert_located(_refusal(result), True, "generate", "exportUri", value, reason)
    else:
        refusal = _refusal(result)
        assert refusal.message == f"File target 'outside.csv' is {reason}."
        assert refusal.location is not None
        assert (refusal.location.file, refusal.location.line, refusal.location.attribute) == (
            "datamimic.xml",
            3,
            "exportUri",
        )
    assert "host" not in result.model_dump_json()


def _assert_sqlite_refusal(result, *, file: str, line: int, chain: tuple[str, ...] = ()) -> None:  # noqa: ANN001
    assert not result.ok, result.diagnostics
    refusal = _refusal(result)
    assert refusal.message.startswith("File target 'ledger.sqlite' is ")
    assert "/" not in refusal.message and "\\" not in refusal.message
    assert refusal.location is not None
    assert (
        refusal.location.file,
        refusal.location.line,
        refusal.location.element,
        refusal.location.attribute,
        refusal.location.include_chain,
    ) == (file, line, "database", "database", chain)


@pytest.mark.parametrize(
    "case", ["relative_write", "output_write", "contained_parent_write"], ids=["relative", "output", "contained_parent"]
)
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_project_relative_writes_stay_in_the_private_copy(tmp_path: Path, case: str, in_step: bool) -> None:
    """Negative control: the same scripts with an inside target run, while the workspace stays untouched."""
    workspace = tmp_path / "workspace"
    (workspace / "data").mkdir(parents=True, exist_ok=True)
    (workspace / "output").mkdir(exist_ok=True)
    result = _run(workspace, _project(workspace, _fixture("accepted", case), in_step=in_step))

    assert result.ok, result.diagnostics
    assert not (workspace / "inside.csv").exists()
    assert not (workspace / "output" / "inside.csv").exists()
    assert [item for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []


@pytest.mark.parametrize("case", ["csv_export", "json_export", "xml_export", "txt_export"])
@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_file_exporter_targets_stay_in_the_private_copy(tmp_path: Path, case: str, in_step: bool) -> None:
    workspace = tmp_path / "workspace"
    result = _run(workspace, _project(workspace, _fixture("accepted", case), in_step=in_step))

    assert result.ok, result.diagnostics
    assert not (workspace / "output").exists()
    assert [item for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_absolute_sqlite_target_is_refused_before_creating_its_parent(tmp_path: Path, in_step: bool) -> None:
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_db"
    element = _fixture("refused", "sqlite_outside_target").replace("@OUTSIDE_DB@", str(outside_db / "ledger"))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    step, chain, _ = _expected(in_step, "database", "database")
    _assert_sqlite_refusal(result, file=step, line=2, chain=chain)
    assert "outside_db" not in result.model_dump_json()
    assert not outside_db.exists()


def test_a_mongo_declaration_is_not_refused(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    mongo = _run(workspace, _project(workspace, _fixture("accepted", "database_mongo_declarations"), in_step=False))
    assert mongo.ok, mongo.diagnostics
    assert [item for item in mongo.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_outside_connection_profile_database_target_is_refused(tmp_path: Path, in_step: bool) -> None:
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_profile_db"
    profile_dir = workspace / ("model/conf" if in_step else "conf")
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "local.env.properties").write_text(f"db.db.database={outside_db / 'ledger'}\n", encoding="utf-8")
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_profile_target"), in_step=in_step))

    step, chain, _ = _expected(in_step, "database", "database")
    _assert_sqlite_refusal(result, file=step, line=2, chain=chain)
    assert not outside_db.exists()


def test_an_outside_environment_property_database_target_is_refused(tmp_path: Path) -> None:
    """Platform properties can replace the SQLite database name before the engine opens it."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_environment_db"
    xml = _project(workspace, _fixture("accepted", "sqlite_environment_target"), in_step=False)
    result = CeBoundedExecutor().execute(
        BoundedExecutionRequest(
            xml=xml,
            descriptor_path=PurePosixPath(PROJECT_ENTRY_PATH),
            allow_side_effects=True,
            environment_properties=(("db.db.database", str(outside_db / "ledger")),),
        )
    )

    _assert_sqlite_refusal(result, file="datamimic.xml", line=2)
    assert not outside_db.exists()


def test_sqlite_profile_comes_from_the_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    profile = workspace / "conf" / "local.env.properties"
    profile.parent.mkdir(parents=True)
    profile.write_text("db.db.database=bank\n", encoding="utf-8")
    snapshot = bounded_executor._snapshot_workspace

    def snapshot_then_edit(source: Path, destination: Path) -> None:
        snapshot(source, destination)
        profile.write_text(f"db.db.database={outside / 'ledger'}\n", encoding="utf-8")

    monkeypatch.setattr(bounded_executor, "_snapshot_workspace", snapshot_then_edit)
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_profile_target"), in_step=False))

    assert result.ok, result.diagnostics
    assert not outside.exists()
    assert not (workspace / "db").exists()


def test_an_outside_sqlite_target_in_a_nested_include_is_refused(tmp_path: Path) -> None:
    """Included XML paths stay entry-relative, as they are at runtime, even two levels down."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_nested_db"
    (workspace / "model").mkdir(parents=True, exist_ok=True)
    (workspace / "model" / "outer.xml").write_text(
        _fixture("accepted", "sqlite_nested_include_outer"), encoding="utf-8"
    )
    inner = _fixture("accepted", "sqlite_nested_include_inner").replace("@OUTSIDE_DB@", str(outside_db / "ledger"))
    (workspace / "model" / "inner.xml").write_text(inner, encoding="utf-8")
    result = _run(workspace, _fixture("accepted", "sqlite_nested_include"))

    _assert_sqlite_refusal(result, file="model/inner.xml", line=2, chain=("datamimic.xml", "model/outer.xml"))
    assert not outside_db.exists()


@pytest.mark.parametrize("runtime", [False, True], ids=["property", "interpolation"])
@pytest.mark.parametrize("inside", [False, True], ids=["outside", "inside"])
def test_sqlite_target_in_a_resolved_include(tmp_path: Path, runtime: bool, inside: bool) -> None:
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_property_include"
    workspace.mkdir(parents=True)
    selector = "step" if runtime else "step.xml"
    (workspace / "step.properties").write_text(f"step={selector}\n", encoding="utf-8")
    database = "bank" if inside else str(outside_db / "ledger")
    step = _fixture("accepted", "sqlite_nested_include_inner").replace("@OUTSIDE_DB@", database)
    (workspace / "step.xml").write_text(step, encoding="utf-8")
    xml = _fixture("accepted", "sqlite_property_include")
    if runtime:
        xml = xml.replace('"{step}"', '"{step}.xml"')
    result = _run(workspace, xml)

    if inside:
        assert result.ok, result.diagnostics
        assert not (workspace / "db").exists()
    else:
        _assert_sqlite_refusal(result, file="step.xml", line=2, chain=("datamimic.xml",))
        assert not outside_db.exists()


def test_an_outside_development_runtime_profile_database_target_is_refused(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_development_db"
    (workspace / "conf").mkdir(parents=True, exist_ok=True)
    (workspace / "conf" / "local.env.properties").write_text(
        f"db.db.database={outside_db / 'ledger'}\n", encoding="utf-8"
    )
    descriptor_path = PurePosixPath(PROJECT_ENTRY_PATH)
    application = create_authoring_application(
        workspace, descriptor_path=descriptor_path, environment={"RUNTIME_ENVIRONMENT": "development"}
    )
    result = application.run(
        RunRequest(
            xml=_project(workspace, _fixture("accepted", "sqlite_default_profile_target"), in_step=False),
            descriptor_path=descriptor_path,
            allow_side_effects=True,
        )
    )

    _assert_sqlite_refusal(result, file="datamimic.xml", line=2)
    assert not outside_db.exists()


@pytest.mark.parametrize("preexisting_db", [False, True], ids=["new_db", "existing_db"])
def test_an_outside_inherited_development_runtime_profile_database_target_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preexisting_db: bool
) -> None:
    """An existing database causes no Python mkdir and must still be refused before the native SQLite open."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_inherited_dev_db"
    outside_db.mkdir(parents=True)
    database = outside_db / "ledger.sqlite"
    if preexisting_db:
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE sentinel (v INTEGER)")
    before = database.read_bytes() if preexisting_db else None
    (workspace / "conf").mkdir(parents=True, exist_ok=True)
    (workspace / "conf" / "local.env.properties").write_text(
        f"db.db.database={outside_db / 'ledger'}\n", encoding="utf-8"
    )
    monkeypatch.setenv("RUNTIME_ENVIRONMENT", "development")
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_default_profile_target"), in_step=False))

    _assert_sqlite_refusal(result, file="datamimic.xml", line=2)
    assert (database.read_bytes() if database.exists() else None) == before


def test_a_shared_properties_include_is_loaded_in_each_step_scope(tmp_path: Path) -> None:
    """A shared properties file declares the SQLite targets of two sibling included steps."""
    workspace = tmp_path / "workspace"
    outside_b = tmp_path / "outside_shared_b"
    workspace.mkdir(parents=True, exist_ok=True)
    for name in ("sqlite_shared_properties_a", "sqlite_shared_properties_b"):
        (workspace / f"{name}.xml").write_text(_fixture("accepted", name), encoding="utf-8")
    shared = (_MODELS / "accepted" / "sqlite_shared.properties").read_text(encoding="utf-8")
    shared = shared.replace("@OUTSIDE_A@", "bank").replace("@OUTSIDE_B@", str(outside_b / "ledger"))
    (workspace / "shared.properties").write_text(shared, encoding="utf-8")
    result = _run(workspace, _fixture("accepted", "sqlite_shared_properties"))

    _assert_sqlite_refusal(result, file="sqlite_shared_properties_b.xml", line=3, chain=("datamimic.xml",))
    assert not outside_b.exists()


def test_properties_in_an_included_descriptor_load_from_its_directory(tmp_path: Path) -> None:
    """Parse-time properties resolve against the descriptor that declares the database, not the entry."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_descriptor_db"
    (workspace / "model").mkdir(parents=True, exist_ok=True)
    (workspace / "model" / "sqlite_descriptor_properties_step.xml").write_text(
        _fixture("accepted", "sqlite_descriptor_properties_step"), encoding="utf-8"
    )
    step_properties = (_MODELS / "accepted" / "sqlite_descriptor_step.properties").read_text(encoding="utf-8")
    (workspace / "model" / "sqlite_descriptor_step.properties").write_text(
        step_properties.replace("@OUTSIDE@", str(outside_db / "ledger")), encoding="utf-8"
    )
    (workspace / "sqlite_descriptor_step.properties").write_text(
        (_MODELS / "accepted" / "sqlite_descriptor_entry.properties").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    result = _run(workspace, _fixture("accepted", "sqlite_descriptor_properties"))

    _assert_sqlite_refusal(result, file="model/sqlite_descriptor_properties_step.xml", line=3, chain=("datamimic.xml",))
    assert not outside_db.exists()
    assert not (workspace / "wrong.sqlite").exists()


def test_an_included_properties_file_is_reread_on_a_second_run(tmp_path: Path) -> None:
    """A long-lived authoring process must not let the parser cache freeze an earlier database target."""
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside_cached_b"
    (workspace / "model").mkdir(parents=True, exist_ok=True)
    (workspace / "model" / "sqlite_cached_properties_step.xml").write_text(
        _fixture("accepted", "sqlite_cached_properties_step"), encoding="utf-8"
    )
    properties = workspace / "model" / "db.properties"
    descriptor_path = PurePosixPath(PROJECT_ENTRY_PATH)
    application = create_authoring_application(workspace, descriptor_path=descriptor_path)
    xml = _fixture("accepted", "sqlite_cached_properties")
    for database in ("bank", str(outside / "ledger")):
        content = f"db.db.database={database}\n"
        # The parser reads the step's copy; the runtime include reads the entry's copy.
        properties.write_text(content, encoding="utf-8")
        (workspace / "db.properties").write_text(content, encoding="utf-8")
        result = application.run(RunRequest(xml=xml, descriptor_path=descriptor_path, allow_side_effects=True))
        if database == "bank":
            assert result.ok, result.diagnostics
        else:
            _assert_sqlite_refusal(
                result, file="model/sqlite_cached_properties_step.xml", line=3, chain=("datamimic.xml",)
            )
            assert not outside.exists()


@pytest.mark.parametrize(
    "database",
    [
        "../../outside_parent/ledger",
        "/outside_absolute/ledger",
        "C:\\outside_drive\\ledger",
        "C:/outside_drive/ledger",
        "\\\\host\\share\\ledger",
    ],
    ids=["parent", "absolute", "drive", "drive_forward_slashes", "unc"],
)
def test_outside_sqlite_path_forms_are_refused(tmp_path: Path, database: str) -> None:
    workspace = tmp_path / "workspace"
    element = _fixture("refused", "sqlite_outside_target").replace("@OUTSIDE_DB@", database)
    result = _run(workspace, _project(workspace, element, in_step=False))

    _assert_sqlite_refusal(result, file="datamimic.xml", line=2)
    assert database not in result.model_dump_json()


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_in_project_sqlite_writes_and_reads_back_in_private_copy(tmp_path: Path, in_step: bool) -> None:
    workspace = tmp_path / "workspace"
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_private_target"), in_step=in_step))

    assert result.ok, result.diagnostics
    assert not (workspace / "db").exists()


@pytest.mark.parametrize("uri", [False, True], ids=["path", "file_uri"])
def test_a_direct_outside_sqlite_connect_is_refused(tmp_path: Path, uri: bool) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside database" / "ledger.sqlite"
    outside.parent.mkdir()
    database = f"{outside.as_uri()}?mode=rwc#private-fragment" if uri else str(outside)
    element = _fixture("refused", "sqlite_connect").replace("@DATABASE@", repr(database)).replace("@URI@", str(uri))
    result = _run(workspace, _project(workspace, element, in_step=True))

    assert not result.ok, result.diagnostics
    diagnostic = _refusal(result)
    assert diagnostic.message.startswith("File target 'ledger.sqlite' is ")
    assert "outside database" not in result.model_dump_json()
    assert "private-fragment" not in result.model_dump_json()
    assert diagnostic.location is not None
    assert (
        diagnostic.location.file,
        diagnostic.location.element,
        diagnostic.location.attribute,
        diagnostic.location.line,
        diagnostic.location.include_chain,
    ) == ("model/10_rows.xml", "execute", "script", 2, ("datamimic.xml",))
    assert not outside.exists()


def test_relative_script_write_uses_current_directory_for_containment(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    outside.mkdir()
    fixture = (
        '<execute type="python">\n'
        "import os\n"
        "from pathlib import Path\n"
        f"os.chdir({str(outside)!r})\n"
        'Path("escape.csv").write_text("value")\n'
        "</execute>\n"
        '<generate name="rows" count="1"><key name="v" constant="1"/></generate>'
    )
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert not result.ok
    assert "escape.csv" in _refusal(result).message
    assert not (outside / "escape.csv").exists()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (r"\\?\C:\private\file.csv", r"C:\private\file.csv"),
        (r"\\?\C:\outside\file.csv", r"C:\outside\file.csv"),
        (r"\\?\UNC\server\share\file.csv", r"\\server\share\file.csv"),
        (r"\\.\C:\outside\file.csv", None),
    ],
)
def test_extended_windows_target_spellings_are_normalised(name: str, expected: str | None) -> None:
    assert _normalise_windows_target(name) == expected


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path behavior")
@pytest.mark.parametrize("kind", ["inside", "outside", "unc", "device"])
def test_bounded_write_checks_windows_extended_paths(tmp_path: Path, kind: str) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside.csv"
    if kind == "inside":
        expression = r'"\\\\?\\" + os.path.join(os.getcwd(), "inside.csv")'
    else:
        target = {
            "outside": "\\\\?\\" + str(outside),
            "unc": r"\\?\UNC\server\share\outside.csv",
            "device": r"\\.\C:\outside.csv",
        }[kind]
        expression = repr(target)
    fixture = (
        '<execute type="python">\n'
        "import os\n"
        f"target = {expression}\n"
        'with open(target, "w") as stream:\n'
        '    stream.write("private")\n'
        "</execute>\n"
        '<generate name="rows" count="1"><key name="v" constant="1"/></generate>'
    )
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    if kind == "inside":
        assert result.ok, result.diagnostics
    else:
        assert not result.ok
        assert _refusal(result)
    assert not outside.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length exporter paths")
@pytest.mark.parametrize("outside", [False, True], ids=["private", "outside"])
def test_exporter_checks_windows_extended_length_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outside: bool
) -> None:
    import shutil
    import tempfile

    workspace = tmp_path / "workspace"
    temporary = tmp_path / "bounded-temp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", "\\\\?\\" + str(temporary))
    removed = shutil.rmtree
    outputs: list[Path] = []

    def observe_cleanup(path, *args, **kwargs):  # noqa: ANN001, ANN202 - shutil callback
        destination = Path(path) / "workspace" / "output" / ("a" * 80) / ("b" * 80)
        if destination.is_dir():
            outputs.extend(destination.glob("*.csv"))
        return removed(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", observe_cleanup)
    workspace.mkdir()
    target = tmp_path / "outside.csv"
    prefix = "\\\\?\\" + str(target) if outside else ("a" * 80 + "/" + "b" * 80)
    (workspace / "targets.properties").write_text(f"prefix={prefix}\n", encoding="utf-8")
    fixture = (
        '<generate name="rows" count="1" target="CSV" exportUri="{prefix}"><key name="v" constant="1"/></generate>'
    )
    xml = _project(workspace, fixture, in_step=True).replace(
        '>\n<include uri="model/10_rows.xml"/>',
        '>\n<include uri="targets.properties"/>\n<include uri="model/10_rows.xml"/>',
    )
    result = _run(workspace, xml)
    if outside:
        assert not result.ok
        diagnostic = _refusal(result)
        assert diagnostic.message.startswith("File target 'outside.csv' is ")
        assert "/" not in diagnostic.message and "\\" not in diagnostic.message
        assert str(tmp_path) not in result.model_dump_json()
        assert diagnostic.location is not None
        assert (diagnostic.location.file, diagnostic.location.element, diagnostic.location.attribute) == (
            "model/10_rows.xml",
            "generate",
            "exportUri",
        )
        assert diagnostic.location.line == 2
        assert diagnostic.location.include_chain == ("datamimic.xml",)
    else:
        assert result.ok, result.diagnostics
        assert outputs and len(str(outputs[0])) > 260
    assert not target.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path behavior")
def test_bounded_write_allows_an_extended_path_longer_than_260_characters(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    fixture = (
        '<execute type="python">\n'
        "import os\n"
        'directory = "\\\\\\\\?\\\\" + os.path.join(os.getcwd(), "a" * 100, "b" * 100)\n'
        "os.makedirs(directory)\n"
        'target = os.path.join(directory, "inside.csv")\n'
        "assert len(target) > 260\n"
        'with open(target, "w") as stream:\n'
        '    stream.write("private")\n'
        "os.remove(target)\n"
        "os.rmdir(directory)\n"
        "os.rmdir(os.path.dirname(directory))\n"
        "</execute>\n"
        '<generate name="rows" count="1"><key name="v" constant="1"/></generate>'
    )
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert result.ok, result.diagnostics


@pytest.mark.parametrize("operation", ["attach", "vacuum"])
def test_sqlite_sql_outside_destination_is_refused(tmp_path: Path, operation: str) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "private host directory" / "ledger.sqlite"
    outside.parent.mkdir()
    sql = (
        f"ATTACH DATABASE '{outside.as_posix()}' AS extra"
        if operation == "attach"
        else f"VACUUM INTO '{outside.as_posix()}'"
    )
    fixture = _fixture("refused", "sqlite_attach").replace("@SQL@", sql)
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert not result.ok, result.diagnostics
    diagnostic = _refusal(result)
    assert "ledger.sqlite" in diagnostic.message
    assert "private host directory" not in result.model_dump_json()
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.element, diagnostic.location.line) == (
        "model/10_rows.xml",
        "execute",
        3,
    )
    assert diagnostic.location.include_chain == ("datamimic.xml",)
    assert not outside.exists()


def test_raw_sqlite_attach_outside_is_refused(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "ledger.sqlite"
    sql = f"ATTACH DATABASE '{outside}' AS extra"
    fixture = _fixture("refused", "sqlite_raw_attach").replace("@SQL@", repr(sql))
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert not result.ok
    assert not outside.exists()


@pytest.mark.parametrize("operation", ["attach", "vacuum"])
def test_direct_sqlite_constructor_refuses_outside_sql(tmp_path: Path, operation: str) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "ledger.sqlite"
    sql = (
        f"ATTACH DATABASE '{outside.as_posix()}' AS extra"
        if operation == "attach"
        else (f"VACUUM INTO '{outside.as_posix()}'")
    )
    fixture = _fixture("refused", "sqlite_raw_attach").replace("sqlite3.connect", "sqlite3.Connection")
    result = _run(workspace, _project(workspace, fixture.replace("@SQL@", repr(sql)), in_step=True))
    assert not result.ok
    assert not outside.exists()


@pytest.mark.parametrize("entrypoint", ["connect", "Connection"])
@pytest.mark.parametrize("operation", ["attach", "vacuum", "outside"])
def test_threaded_sqlite_targets(tmp_path: Path, entrypoint: str, operation: str) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside.sqlite"
    sql = {
        "attach": "ATTACH DATABASE 'inside.sqlite' AS extra",
        "vacuum": "VACUUM INTO 'backup.sqlite'",
        "outside": f"ATTACH DATABASE '{outside.as_posix()}' AS extra",
    }[operation]
    fixture = (
        '<execute type="python">\n'
        "import sqlite3, threading\n"
        "errors = []\n"
        "def work():\n"
        "    try:\n"
        f'        connection = sqlite3.{entrypoint}(":memory:")\n'
        f"        connection.execute({sql!r})\n"
        "        connection.close()\n"
        "    except Exception as error:\n"
        "        errors.append(str(error))\n"
        "thread = threading.Thread(target=work)\n"
        "thread.start()\n"
        "thread.join()\n"
        + ("assert errors and 'authorized' in errors[0]\n" if operation == "outside" else "assert not errors, errors\n")
        + "</execute>\n"
        + '<generate name="rows" count="1"><key name="v" constant="1"/></generate>'
    )
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert result.ok, result.diagnostics
    assert not outside.exists()


def test_direct_sqlite_constructor_allows_private_and_memory_attach(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    fixture = (
        '<execute type="python">\n'
        "import sqlite3\n"
        'with sqlite3.Connection(":memory:") as connection:\n'
        "    assert isinstance(connection, sqlite3.Connection)\n"
        "    connection.execute(\"ATTACH DATABASE 'inside.sqlite' AS private_db\")\n"
        "    connection.execute(\"ATTACH DATABASE ':memory:' AS memory_db\")\n"
        'with sqlite3.connect(":memory:") as connection:\n'
        "    assert isinstance(connection, sqlite3.Connection)\n"
        "assert sqlite3.dbapi2.Connection is sqlite3.Connection\n"
        "assert sqlite3.dbapi2.connect is sqlite3.connect\n"
        "class CustomConnection(sqlite3.Connection):\n"
        "    pass\n"
        'with sqlite3.dbapi2.connect(":memory:", factory=CustomConnection) as connection:\n'
        "    assert type(connection) is CustomConnection\n"
        "import sys\n"
        "if sys.version_info[:2] in ((3, 11), (3, 12)):\n"
        '    with sqlite3.connect(":memory:", 5.0, 0, None, True, CustomConnection) as connection:\n'
        "        assert type(connection) is CustomConnection\n"
        "</execute>\n"
        '<generate name="rows" count="1"><key name="v" constant="1"/></generate>'
    )
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert result.ok, result.diagnostics
    assert not (workspace / "inside.sqlite").exists()


@pytest.mark.parametrize("entrypoint", ["connect", "Connection"])
def test_sqlite_temp_storage_is_in_memory_and_empty_attach_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrypoint: str
) -> None:
    import tempfile

    workspace = tmp_path / "workspace"
    outside = tmp_path / "observed-temp"
    outside.mkdir()
    tempfile.gettempdir()  # The observed directory is for native SQLite, not the parent's private-workspace copy.
    for key in ("SQLITE_TMPDIR", "TMP", "TEMP"):
        monkeypatch.setenv(key, str(outside))
    script = f"""
<execute type="python">
import os
import sqlite3
import threading
observed = []
finished = threading.Event()
def monitor():
    while not finished.is_set():
        observed.extend(os.listdir({str(outside)!r}))
thread = threading.Thread(target=monitor)
thread.start()
try:
    with sqlite3.{entrypoint}(":memory:") as connection:
        assert connection.execute("PRAGMA temp_store").fetchone() == (2,)
        connection.execute("CREATE TEMP TABLE stage(v BLOB)")
        connection.executemany("INSERT INTO stage VALUES (?)", ((os.urandom(2048),) for _ in range(12000)))
        plan = connection.execute("EXPLAIN QUERY PLAN SELECT COUNT(*) FROM (SELECT v FROM stage ORDER BY v)")
        assert any("USE TEMP B-TREE" in row[3] for row in plan)
        assert connection.execute("SELECT COUNT(*) FROM (SELECT v FROM stage ORDER BY v)").fetchone() == (12000,)
        try:
            connection.execute("ATTACH DATABASE '' AS temporary_db")
        except sqlite3.DatabaseError:
            pass
        else:
            raise AssertionError("an empty SQLite attachment must be refused")
finally:
    finished.set()
    thread.join()
assert not observed
</execute>
<generate name="rows" count="1"><key name="v" constant="1"/></generate>
"""
    result = _run(workspace, _project(workspace, script.strip(), in_step=True))
    assert result.ok, result.diagnostics
    assert list(outside.iterdir()) == []


def test_engine_sqlite_temp_store_and_empty_attach(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = RdbmsConnectionConfig(
        dbms=Dbms.SQLITE, database="main", host=None, port=None, user=None, password=None, db_schema=None
    )
    with file_target_scope(file_target_check(tmp_path, tmp_path)):
        engine = RdbmsClient(config, task_id="test")._create_engine()
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA temp_store").scalar_one() == 2
            with pytest.raises(SourceOutsideProjectError, match="temporary SQLite database"):
                connection.exec_driver_sql("ATTACH DATABASE '' AS temporary_db")


def test_empty_sqlite_attach_has_a_located_refusal(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    fixture = _fixture("refused", "sqlite_attach").replace("@SQL@", "ATTACH DATABASE '' AS temporary_db")
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert not result.ok
    diagnostic = _refusal(result)
    assert "temporary SQLite database" in diagnostic.message
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.element, diagnostic.location.line) == (
        "model/10_rows.xml",
        "execute",
        3,
    )
    assert diagnostic.location.include_chain == ("datamimic.xml",)


@pytest.mark.parametrize("route", ["engine", "raw"])
def test_private_sqlite_vacuum_into_succeeds(tmp_path: Path, route: str) -> None:
    workspace = tmp_path / "workspace"
    if route == "engine":
        fixture = _fixture("refused", "sqlite_attach").replace("@SQL@", "VACUUM INTO 'backup.sqlite'")
    else:
        fixture = _fixture("refused", "sqlite_raw_attach").replace("@SQL@", repr("VACUUM INTO 'backup.sqlite'"))
    fixture += '\n<execute type="python">\nfrom pathlib import Path\nassert Path("backup.sqlite").is_file()\n</execute>'
    result = _run(workspace, _project(workspace, fixture, in_step=True))
    assert result.ok, result.diagnostics
    assert not (workspace / "backup.sqlite").exists()


@pytest.mark.parametrize("resource", ["include", "properties", "profile"])
@pytest.mark.parametrize("outside", [False, True], ids=["private", "outside"])
def test_side_effect_run_checks_project_resources(tmp_path: Path, resource: str, outside: bool) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    if resource == "include":
        name, content = (
            "step.xml",
            '<setup><generate name="rows" count="1"><key name="v" constant="1"/></generate></setup>',
        )
        xml = '<setup><include uri="@RESOURCE@"/></setup>'
    elif resource == "properties":
        name, content = "config.properties", "count=1\n"
        xml = (
            '<setup><include uri="@RESOURCE@"/>'
            '<generate name="rows" count="{count}"><key name="v" constant="1"/></generate></setup>'
        )
    else:
        name, content = "local.env.properties", "db.db.database=bank\n"
        xml = f"<setup>{_fixture('accepted', 'sqlite_profile_target')}</setup>"
        (workspace / "conf").mkdir()
    target = (tmp_path if outside else workspace / "conf" if resource == "profile" else workspace) / name
    target.write_text(content, encoding="utf-8")
    if resource == "profile" and outside:
        try:
            (workspace / "conf" / name).symlink_to(target)
        except OSError:
            pytest.skip("file symlinks unavailable")
    path = f"../{name}" if outside and resource != "profile" else name
    result = _run(workspace, xml.replace("@RESOURCE@", path))
    assert result.ok is not outside, result.diagnostics


def test_engine_parameterized_and_allowed_sqlite_attaches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config = RdbmsConnectionConfig(
        dbms=Dbms.SQLITE, database="main", host=None, port=None, user=None, password=None, db_schema=None
    )
    client = RdbmsClient(config, task_id="test")
    with file_target_scope(file_target_check(tmp_path, tmp_path)):
        engine = client._create_engine()
        with engine.connect() as connection:
            with pytest.raises(SourceOutsideProjectError, match="undetermined"):
                connection.exec_driver_sql("ATTACH DATABASE ? AS extra", (str(tmp_path.parent / "outside.sqlite"),))
            connection.exec_driver_sql("ATTACH DATABASE 'inside.sqlite' AS extra")
            connection.exec_driver_sql("ATTACH DATABASE ':memory:' AS mem")
            connection.exec_driver_sql("ATTACH DATABASE 'file:shared?mode=memory' AS mem_uri")
    assert (tmp_path / "inside.sqlite").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX literal URI filename and traversal")
def test_memory_uri_literal_filename_cannot_escape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "file:").mkdir()
    monkeypatch.chdir(workspace)
    config = RdbmsConnectionConfig(
        dbms=Dbms.SQLITE, database="main", host=None, port=None, user=None, password=None, db_schema=None
    )
    with file_target_scope(file_target_check(workspace, workspace)):
        engine = RdbmsClient(config, task_id="test")._create_engine()
        with engine.connect() as connection, pytest.raises(SourceOutsideProjectError):
            connection.exec_driver_sql("ATTACH DATABASE 'file:/../../escaped.sqlite?mode=memory' AS extra")
    assert not list(tmp_path.parent.glob("escaped.sqlite*"))


def test_unbounded_engine_can_attach_outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    config = RdbmsConnectionConfig(
        dbms=Dbms.SQLITE, database="main", host=None, port=None, user=None, password=None, db_schema=None
    )
    client = RdbmsClient(config, task_id="test")
    outside = tmp_path / "outside.sqlite"
    with client._create_engine().connect() as connection:
        connection.exec_driver_sql(f"ATTACH DATABASE '{outside.as_posix()}' AS extra")
    assert outside.exists()


def test_normal_cli_run_can_attach_outside(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.sqlite"
    sql = f"ATTACH DATABASE '{outside.as_posix()}' AS extra"
    xml = _project(workspace, _fixture("refused", "sqlite_attach").replace("@SQL@", sql), in_step=False)
    (workspace / "datamimic.xml").write_text(xml, encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, "-m", "datamimic_ce.interfaces.cli", "run", "datamimic.xml"],
        cwd=workspace,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert outside.exists()


def test_python_api_can_attach_outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from datamimic_ce.interfaces.python.datamimic import DataMimic

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.sqlite"
    sql = f"ATTACH DATABASE '{outside.as_posix()}' AS extra"
    xml = _project(workspace, _fixture("refused", "sqlite_attach").replace("@SQL@", sql), in_step=False)
    descriptor = workspace / "datamimic.xml"
    descriptor.write_text(xml, encoding="utf-8")
    monkeypatch.chdir(workspace)
    DataMimic(descriptor).parse_and_execute()
    assert outside.exists()


def test_run_project_can_write_outside_sqlite(tmp_path: Path) -> None:
    from datamimic_ce.authoring.domain.project_run import ProjectParam, ProjectRunRequest

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside.sqlite"
    xml = (
        '<setup rngSeed="1">'
        '<database id="db" dbms="sqlite" database="{DB_PATH}"/>'
        '<generate name="rows" count="1" target="db" targetEntity="t" createTable="true">'
        '<id name="v" generator="IncrementGenerator"/></generate></setup>'
    )
    (workspace / "datamimic.xml").write_text(xml, encoding="utf-8")
    acceptance = workspace / "acceptance"
    acceptance.mkdir()
    (acceptance / "build.json").write_text(
        '{"version":"5.0","environment_bindings":[{"environment":"db","family":"database"}],'
        '"expectations":[{"kind":"exact_count","subject":{"kind":"product","product":"rows"},"count":1}]}',
        encoding="utf-8",
    )
    result = create_authoring_application(workspace, descriptor_path=PROJECT_ENTRY_PATH).run_project(
        ProjectRunRequest(
            allow_side_effects=True,
            timeout_seconds=300,
            params=(ProjectParam(name="DB_PATH", value=str(outside.with_suffix(""))),),
        )
    )
    assert result.outcome == "completed", result.model_dump_json()
    assert outside.exists()
    with sqlite3.connect(outside) as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (1,)


def _link_dir(link: Path, outside: Path) -> None:
    try:
        link.symlink_to(outside, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
        if result.returncode != 0:
            pytest.skip("host cannot create a directory symlink or junction")


def test_sqlite_database_path_is_resolved_at_the_point_of_use(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    outside.mkdir()
    database = outside / "ledger.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE sentinel (v INTEGER)")
    before = database.read_bytes()
    element = _fixture("refused", "sqlite_link").replace("@OUTSIDE@", repr(str(outside)))
    result = _run(workspace, _project(workspace, element, in_step=True))

    _assert_sqlite_refusal(result, file="model/10_rows.xml", line=2, chain=("datamimic.xml",))
    assert database.read_bytes() == before
    assert str(outside) not in result.model_dump_json()


def test_sqlite_engine_checks_link_target_even_when_the_database_exists(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise engine creation directly so a parse-time refusal cannot mask a missing native-open check."""
    private = tmp_path / "private"
    private.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    database = outside / "ledger.sqlite"
    sqlite3.connect(database).close()
    _link_dir(private / "db", outside)
    monkeypatch.chdir(private)
    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms=Dbms.SQLITE, database="ledger", user=None, password=None, host=None, port=None, db_schema=None
        ),
        task_id="bounded",
    )

    with file_target_scope(file_target_check(private, private)), pytest.raises(SourceOutsideProjectError) as found:
        client._create_engine()
    assert (
        found.value.build_reason
        == "File target 'ledger.sqlite' is a path that resolves outside the private bounded workspace."
    )
    assert client.engine is None


@pytest.mark.parametrize("dbms", [Dbms.POSTGRESQL, Dbms.MYSQL, Dbms.ORACLE, Dbms.MSSQL])
def test_network_database_engine_creation_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dbms: Dbms
) -> None:
    client = RdbmsClient(
        RdbmsConnectionConfig(
            dbms=dbms, database="bank", user="user", password="pw", host="localhost", port=9999, db_schema=None
        ),
        task_id="bounded",
    )
    engine = object()
    monkeypatch.setattr(client, "_new_engine", lambda url, **kwargs: engine)
    with file_target_scope(file_target_check(tmp_path, tmp_path)):
        assert client._create_engine() is engine


def test_the_narrow_hook_leaves_processes_and_sockets_alone(tmp_path: Path) -> None:
    probe = (
        "import os, socket, subprocess, sys\n"
        "from pathlib import Path\n"
        "from datamimic_ce.authoring.adapters.bounded_executor_child import _contain_side_effect_writes\n"
        "_contain_side_effect_writes(Path(sys.argv[1]))\n"
        "with socket.socket() as sock:\n"
        "    sock.bind(('127.0.0.1', 0))\n"
        "if os.name == 'posix':\n"
        "    with socket.socket(socket.AF_UNIX) as sock:\n"
        "        sock.bind(str(Path(sys.argv[1]) / 'inside.sock'))\n"
        "if sys.platform == 'linux':\n"
        "    with socket.socket(socket.AF_UNIX) as sock:\n"
        "        sock.bind(f'\\0w869-test-{os.getpid()}')\n"
        "subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
        "open(os.devnull, 'w').close()\n"
        "print('allowed')\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe, str(tmp_path)], capture_output=True, text=True, check=True, timeout=60
    )
    assert completed.stdout.strip() == "allowed", completed.stderr


@pytest.mark.skipif(os.name != "posix", reason="exercises POSIX filesystem sockets")
def test_an_outside_filesystem_socket_bind_is_refused(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside.sock"
    element = _fixture("refused", "socket_bind").replace("@OUTSIDE@", repr(str(outside)))
    result = _run(workspace, _project(workspace, element, in_step=True))

    assert not result.ok, result.diagnostics
    diagnostic = _refusal(result)
    assert diagnostic.message == "File target 'outside.sock' is an absolute path."
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.element, diagnostic.location.line) == (
        "model/10_rows.xml",
        "execute",
        2,
    )
    assert diagnostic.location.attribute == "script"
    assert diagnostic.location.include_chain == ("datamimic.xml",)
    assert not outside.exists()


def test_a_link_escape_is_refused_with_a_located_issue(tmp_path: Path) -> None:
    probe = (
        "import os, subprocess, sys, tempfile\n"
        "from pathlib import Path\n"
        "from datamimic_ce.authoring.adapters.bounded_executor_child import _contain_side_effect_writes\n"
        "from datamimic_ce.errors import SourceOutsideProjectError\n"
        "temporary = tempfile.mkdtemp()\n"
        "private = Path(temporary) / 'private'\n"
        "private.mkdir()\n"
        "outside = Path(temporary) / 'outside'\n"
        "outside.mkdir()\n"
        "link = private / 'link'\n"
        "try:\n"
        "    link.symlink_to(outside, target_is_directory=True)\n"
        "except OSError:\n"
        "    if os.name != 'nt':\n"
        "        raise\n"
        "    result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(outside)], capture_output=True)\n"
        "    if result.returncode != 0:\n"
        "        print('skip', result.stderr.decode(errors='replace'))\n"
        "        raise SystemExit\n"
        "_contain_side_effect_writes(private)\n"
        "try:\n"
        "    (link / 'escaped.csv').write_text('x', encoding='utf-8')\n"
        "except SourceOutsideProjectError as error:\n"
        "    print('refused', 'I605' in str(error), 'escaped.csv' in str(error))\n"
        "else:\n"
        "    print('allowed', (outside / 'escaped.csv').exists())\n"
    )
    completed = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True, timeout=60)
    outcome = completed.stdout.strip()
    if outcome.startswith("skip"):
        pytest.skip(outcome)
    assert outcome == "refused True True", completed.stderr


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_relative_symlink_escape_reports_only_the_basename(tmp_path: Path, in_step: bool) -> None:
    """A project-relative alias that resolves outside must not put the alias or a host path in any report."""
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    outside.mkdir(parents=True, exist_ok=True)
    element = _fixture("refused", "relative_symlink").replace("@OUTSIDE@", repr(str(outside)))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    if not result.ok and not any(item.code is IssueCode.PARSER_VALIDATION_FAILED for item in result.diagnostics):
        pytest.skip("this host cannot create the symlink or junction needed for the escape")

    refusal = _refusal(result)
    reason = "a path that resolves outside the private bounded workspace"
    assert refusal.message == f"File target 'escaped.csv' is {reason}."
    step, chain, path = _expected(in_step, "execute", "script")
    assert refusal.path[:2] == path[:2]
    assert refusal.path[-1] == "script"
    assert refusal.location is not None
    assert (refusal.location.file, refusal.location.include_chain) == (step, chain)
    assert (refusal.location.element, refusal.location.attribute, refusal.location.line) == ("execute", "script", 2)
    assert not (outside / "escaped.csv").exists()

    alias = "link/escaped.csv" if os.name == "posix" else "link\\escaped.csv"
    errors = (
        outside_write_error(alias),
        outside_target_project_error(alias, "execute", line=2, attribute="script"),
    )
    texts = (
        refusal.message,
        str(refusal.location),
        result.model_dump_json(),
        *(f"{error.build_reason} {error!s}" for error in errors),
    )
    for error in errors:
        assert error.build_reason == f"File target 'escaped.csv' is {reason}."
    for text in texts:
        assert alias not in text
        assert str(outside) not in text
        assert str(workspace) not in text
    assert all("escaped.csv" in text for text in (refusal.message, result.model_dump_json()))


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_an_arbitrary_outside_mkdir_is_still_refused(tmp_path: Path, in_step: bool) -> None:
    """An arbitrary directory must not be created outside the private copy."""
    workspace = tmp_path / "workspace"
    outside = tmp_path / "arbitrary"
    element = _fixture("refused", "mkdir").replace("@OUTSIDE@", repr(str(outside)))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    refusal = _refusal(result)
    reason = "a drive or UNC path" if os.name == "nt" else "an absolute path"
    assert refusal.message == f"File target 'arbitrary' is {reason}."
    step, chain, path = _expected(in_step, "execute", "script")
    assert refusal.path[:2] == path[:2]
    assert refusal.path[-1] == "script"
    assert refusal.location is not None
    assert (refusal.location.file, refusal.location.include_chain) == (step, chain)
    assert (refusal.location.element, refusal.location.attribute, refusal.location.line) == ("execute", "script", 2)
    assert not outside.exists()
