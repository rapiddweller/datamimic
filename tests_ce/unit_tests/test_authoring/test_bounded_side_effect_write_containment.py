# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#869: bounded runs with side effects confine file writes to the private copy.

Declared file-target attributes are refused in preflight with a located I605; writes that no attribute names are
refused by the child's narrow audit hook and inherit the active statement's location. Process starts, sockets and
declared database, MongoDB and Kafka-like clients are outside that hook.
"""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, BoundedExecutionRequest, RunRequest
from datamimic_ce.errors import IssueCode, outside_target_project_error, outside_write_error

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
def test_an_outside_declared_export_target_is_located_before_the_copy(
    tmp_path: Path, case: str, value: str, reason: str, in_step: bool
) -> None:
    workspace = tmp_path / "workspace"
    element = _fixture("refused", "export_uri").replace("@OUTSIDE@", value)
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    assert not result.ok, result.diagnostics
    _assert_located(_refusal(result), in_step, "generate", "exportUri", value, reason)
    assert not (tmp_path / "outside.csv").exists()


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
def test_declared_database_target_is_written_and_mongo_declaration_is_not_refused(
    tmp_path: Path, in_step: bool
) -> None:
    """A declared SQLite target is a real effect even though file writes are confined to the private copy."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_db"
    element = _fixture("accepted", "sqlite_outside_target").replace("@OUTSIDE_DB@", str(outside_db / "ledger"))
    result = _run(workspace, _project(workspace, element, in_step=in_step))

    assert result.ok, result.diagnostics
    assert [item for item in result.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []
    assert outside_db.is_dir()
    database = outside_db / "ledger.sqlite"
    assert database.exists()
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)
    assert not (workspace / "db").exists()

    mongo = _run(workspace, _project(workspace, _fixture("accepted", "database_mongo_declarations"), in_step=False))
    assert mongo.ok, mongo.diagnostics
    assert [item for item in mongo.diagnostics if item.code is IssueCode.PARSER_VALIDATION_FAILED] == []


@pytest.mark.parametrize("in_step", [False, True], ids=["entry", "step"])
def test_a_connection_profile_database_target_is_written(tmp_path: Path, in_step: bool) -> None:
    """The allowlist uses the resolved profile value, not the XML attribute the profile replaces."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_profile_db"
    profile_dir = workspace / ("model/conf" if in_step else "conf")
    profile_dir.mkdir(parents=True, exist_ok=True)
    (profile_dir / "local.env.properties").write_text(f"db.db.database={outside_db / 'ledger'}\n", encoding="utf-8")
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_profile_target"), in_step=in_step))

    assert result.ok, result.diagnostics
    assert outside_db.is_dir()
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_an_environment_property_database_target_is_written(tmp_path: Path) -> None:
    """Platform properties can replace the SQLite database name before the engine opens it."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_environment_db"
    xml = _project(workspace, _fixture("accepted", "sqlite_environment_target"), in_step=False)
    result = CeBoundedExecutor().execute(
        BoundedExecutionRequest(
            xml=xml,
            allow_side_effects=True,
            environment_properties=(("db.db.database", str(outside_db / "ledger")),),
        )
    )

    assert result.ok, result.diagnostics
    assert outside_db.is_dir()
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_a_sqlite_target_in_a_nested_include_is_written(tmp_path: Path) -> None:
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

    assert result.ok, result.diagnostics
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_a_property_backed_include_sqlite_target_is_written(tmp_path: Path) -> None:
    """A property-backed include resolves before its SQLite target is collected."""
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_property_include"
    workspace.mkdir(parents=True)
    (workspace / "step.properties").write_text("step=step.xml\n", encoding="utf-8")
    step = _fixture("accepted", "sqlite_nested_include_inner").replace("@OUTSIDE_DB@", str(outside_db / "ledger"))
    (workspace / "step.xml").write_text(step, encoding="utf-8")
    result = _run(workspace, _fixture("accepted", "sqlite_property_include"))

    assert result.ok, result.diagnostics
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_a_development_runtime_profile_database_target_is_written(tmp_path: Path) -> None:
    """The allowlist uses the runtime environment the child receives, not a fixed production profile."""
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

    assert result.ok, result.diagnostics
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


@pytest.mark.parametrize("preexisting_db", [False, True], ids=["new_db", "existing_db"])
def test_an_inherited_development_runtime_profile_database_target_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preexisting_db: bool
) -> None:
    """The inherited RUNTIME_ENVIRONMENT must resolve the allowlist the child uses for its SQLite target.

    A new database needs the declared-parent `mkdir` exception; an existing file skips that Python-level event, so
    only a correct allowlist can explain the native SQLite write staying outside the private copy.
    """
    workspace = tmp_path / "workspace"
    outside_db = tmp_path / "outside_inherited_dev_db"
    outside_db.mkdir(parents=True)
    if preexisting_db:
        sqlite3.connect(outside_db / "ledger.sqlite").close()
    (workspace / "conf").mkdir(parents=True, exist_ok=True)
    (workspace / "conf" / "local.env.properties").write_text(
        f"db.db.database={outside_db / 'ledger'}\n", encoding="utf-8"
    )
    monkeypatch.setenv("RUNTIME_ENVIRONMENT", "development")
    result = _run(workspace, _project(workspace, _fixture("accepted", "sqlite_default_profile_target"), in_step=False))

    assert result.ok, result.diagnostics
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_a_shared_properties_include_is_loaded_in_each_step_scope(tmp_path: Path) -> None:
    """A shared properties file declares the SQLite targets of two sibling included steps."""
    workspace = tmp_path / "workspace"
    outside_a = tmp_path / "outside_shared_a"
    outside_b = tmp_path / "outside_shared_b"
    workspace.mkdir(parents=True, exist_ok=True)
    for name in ("sqlite_shared_properties_a", "sqlite_shared_properties_b"):
        (workspace / f"{name}.xml").write_text(_fixture("accepted", name), encoding="utf-8")
    shared = (_MODELS / "accepted" / "sqlite_shared.properties").read_text(encoding="utf-8")
    shared = shared.replace("@OUTSIDE_A@", str(outside_a / "ledger")).replace("@OUTSIDE_B@", str(outside_b / "ledger"))
    (workspace / "shared.properties").write_text(shared, encoding="utf-8")
    result = _run(workspace, _fixture("accepted", "sqlite_shared_properties"))

    assert result.ok, result.diagnostics
    for outside in (outside_a, outside_b):
        with sqlite3.connect(outside / "ledger.sqlite") as connection:
            assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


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

    assert result.ok, result.diagnostics
    with sqlite3.connect(outside_db / "ledger.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)
    assert not (workspace / "wrong.sqlite").exists()


def test_an_included_properties_file_is_reread_on_a_second_run(tmp_path: Path) -> None:
    """A long-lived authoring process must not let the parser cache freeze an earlier database target."""
    workspace = tmp_path / "workspace"
    outside_a = tmp_path / "outside_cached_a"
    outside_b = tmp_path / "outside_cached_b"
    (workspace / "model").mkdir(parents=True, exist_ok=True)
    (workspace / "model" / "sqlite_cached_properties_step.xml").write_text(
        _fixture("accepted", "sqlite_cached_properties_step"), encoding="utf-8"
    )
    properties = workspace / "model" / "db.properties"
    descriptor_path = PurePosixPath(PROJECT_ENTRY_PATH)
    application = create_authoring_application(workspace, descriptor_path=descriptor_path)
    xml = _fixture("accepted", "sqlite_cached_properties")
    for outside in (outside_a, outside_b):
        content = f"db.db.database={outside / 'ledger'}\n"
        # The parser reads the step's copy; the runtime include reads the entry's copy.
        properties.write_text(content, encoding="utf-8")
        (workspace / "db.properties").write_text(content, encoding="utf-8")
        result = application.run(RunRequest(xml=xml, descriptor_path=descriptor_path, allow_side_effects=True))
        assert result.ok, result.diagnostics
        with sqlite3.connect(outside / "ledger.sqlite") as connection:
            assert connection.execute("SELECT COUNT(*) FROM t").fetchone() == (2,)


def test_the_narrow_hook_leaves_processes_and_sockets_alone(tmp_path: Path) -> None:
    probe = (
        "import os, socket, subprocess, sys\n"
        "from pathlib import Path\n"
        "from datamimic_ce.authoring.adapters.bounded_executor_child import _contain_side_effect_writes\n"
        "_contain_side_effect_writes(Path(sys.argv[1]))\n"
        "socket.socket().close()\n"
        "subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
        "open(os.devnull, 'w').close()\n"
        "print('allowed')\n"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe, str(tmp_path)], capture_output=True, text=True, check=True, timeout=60
    )
    assert completed.stdout.strip() == "allowed", completed.stderr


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
    """Only a declared SQLite database path may create directories outside the private copy."""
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
