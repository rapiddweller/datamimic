"""The CE executor keeps complete evidence and owns private process resources."""

import os
import sys
import time
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor, _snapshot_workspace
from datamimic_ce.authoring.adapters.workspace import AuthoringWorkspaceContext
from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest
from datamimic_ce.errors import IssueCode

_XML = '<setup rngSeed="7"><generate name="rows" count="3"><key name="id" generator="IncrementGenerator"/></generate></setup>'


def test_executor_keeps_full_capture_beyond_response_sample():
    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert result.ok, result.diagnostics
    product = result.captured.get("rows")
    assert len(product.rows) == 3
    assert product.capture.observed == 3
    assert product.capture.complete
    assert result.smoke_export.requested is False


def test_bounded_child_does_not_import_a_package_shadowing_datamimic_ce_from_the_launch_directory(
    tmp_path, monkeypatch
):
    import subprocess

    from datamimic_ce.authoring.adapters import bounded_executor

    shadow = tmp_path / "datamimic_ce"
    shadow.mkdir()
    marker = tmp_path / "shadow-imported"
    (shadow / "__init__.py").write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PYTHONPATH", raising=False)
    commands = []
    popen = subprocess.Popen

    def launch(command, **kwargs):
        commands.append(command)
        return popen(command, **kwargs)

    monkeypatch.setattr(bounded_executor.subprocess, "Popen", launch)

    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))

    assert result.ok, result.diagnostics
    assert result.captured.get("rows").rows == ({"id": 1}, {"id": 2}, {"id": 3})
    assert not marker.exists()
    assert "-P" in commands[0]


def test_private_workspace_preserves_relative_sources_without_host_writes(tmp_path):
    folder = tmp_path / "nested"
    folder.mkdir()
    (folder / "rows.csv").write_text("id\n1\n2\n", encoding="utf-8")
    original = folder / "input.xml"
    original.write_text("original descriptor", encoding="utf-8")
    workspace = AuthoringWorkspaceContext(tmp_path, PurePosixPath("nested/input.xml"))
    xml = '<setup rngSeed="7"><generate name="rows" source="rows.csv" separator="," distribution="ordered" target="JSON"/></setup>'
    result = CeBoundedExecutor(workspace).execute(
        BoundedExecutionRequest(xml=xml, descriptor_path=workspace.descriptor_path, smoke_export=True)
    )
    assert result.ok, result.diagnostics
    assert result.captured.get("rows").rows == ({"id": "1"}, {"id": "2"})
    assert result.smoke_export.requested and result.smoke_export.failed_exporters == 0
    assert original.read_text() == "original descriptor"
    assert sorted(path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")) == [
        "nested",
        "nested/input.xml",
        "nested/rows.csv",
    ]


@pytest.mark.parametrize("environment", [".venv", "venv"])
def test_snapshot_omits_root_python_environments_but_keeps_nested_resources(tmp_path, environment):
    source = tmp_path / "project"
    source.mkdir()
    (source / environment).mkdir()
    (source / environment / "private.txt").write_text("runtime-only")
    data = source / "data" / environment
    data.mkdir(parents=True)
    (data / "rows.csv").write_text("id\n1\n2\n")
    destination = tmp_path / "snapshot"

    _snapshot_workspace(source, destination)

    assert not (destination / environment).exists()
    assert (destination / "data" / environment / "rows.csv").read_text() == "id\n1\n2\n"


def test_project_root_with_python_environment_can_build_relative_sources(tmp_path):
    environment = tmp_path / ".venv" / "bin"
    environment.mkdir(parents=True)
    try:
        (environment / "python").symlink_to(sys.executable)
    except OSError:
        pytest.skip("native symlink privilege unavailable")
    data = tmp_path / "data"
    data.mkdir()
    (data / "rows.csv").write_text("id\n1\n2\n")

    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(
        BoundedExecutionRequest(
            xml='<setup rngSeed="7"><generate name="rows" source="data/rows.csv" distribution="ordered">'
            '<key name="id" script="int(this.id)"/></generate></setup>'
        )
    )

    assert result.ok, result.diagnostics
    assert result.captured.get("rows").rows == ({"id": 1}, {"id": 2})
    assert (environment / "python").is_symlink()


def test_snapshot_rejects_symlinks(tmp_path):
    try:
        (tmp_path / "resource").symlink_to(tmp_path.parent)
    except OSError:
        pytest.skip("native symlink privilege unavailable; Windows junction control remains")
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(
        BoundedExecutionRequest(xml='<setup><generate name="rows" source="rows.csv"/></setup>')
    )
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.ENVIRONMENT
    assert str(tmp_path) not in result.diagnostics[0].message


def test_bound_descriptor_mismatch_is_a_typed_failure(tmp_path):
    workspace = AuthoringWorkspaceContext(tmp_path, PurePosixPath("nested/input.xml"))
    result = CeBoundedExecutor(workspace).execute(BoundedExecutionRequest(xml=_XML))
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.DESCRIPTOR


def test_runtime_uses_explicit_profile_loader(tmp_path, monkeypatch):
    from datamimic_ce.engine.dsl.api import DescriptorParser
    from datamimic_ce.engine.runtime.api import run
    from datamimic_ce.engine.runtime.contracts import RunRequest

    descriptor = tmp_path / "model.xml"
    descriptor.write_text("<setup/>")

    def loader(directory, environment):
        return {}

    original = DescriptorParser.parse
    observed = []

    def parse(*args, **kwargs):
        observed.append(kwargs["profile_loader"])
        return original(*args, **kwargs)

    monkeypatch.setattr(DescriptorParser, "parse", parse)
    run(RunRequest(descriptor_path=descriptor, profile_loader=loader))
    assert observed == [loader]


def test_workspace_profile_loader_has_no_home_or_cwd_fallback(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    (tmp_path / "environment.env.properties").write_text("db.db.password=outside")
    monkeypatch.chdir(tmp_path)
    workspace = AuthoringWorkspaceContext(root)
    assert workspace.load_connection_profile(root, "environment") == {}
    with pytest.raises(ValueError):
        workspace.load_connection_profile(root, "../environment")


@pytest.mark.parametrize(
    ("xml", "code", "line"),
    [
        ('<setup>\n<generate name="r" minCount="4" maxCount="3"/>\n</setup>', IssueCode.PARSER_VALIDATION_FAILED, 2),
        ('<setup>\n<generate name="r" minCount="private-value"/>\n</setup>', IssueCode.PARSER_VALIDATION_FAILED, 2),
        ("<setup>\n<generate></setup>", IssueCode.PARSER_DESCRIPTOR_INVALID_XML, 2),
        ('<!DOCTYPE setup [<!ENTITY x "private-value">]><setup/>', IssueCode.PARSER_DESCRIPTOR_INVALID_XML, None),
    ],
)
def test_preflight_reports_descriptor_errors_before_execution(tmp_path, xml, code, line):
    workspace = AuthoringWorkspaceContext(tmp_path, PurePosixPath("nested/input.xml"))
    request = BoundedExecutionRequest(xml=xml, descriptor_path=workspace.descriptor_path, max_count=7)
    result = CeBoundedExecutor(workspace).execute(request)

    assert not result.base_run_ok
    assert result.captured.products == ()
    assert result.captured.max_count == 7
    (diagnostic,) = result.diagnostics
    assert diagnostic.code is code
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line) == ("nested/input.xml", line)
    assert "private-value" not in diagnostic.model_dump_json()


def test_pure_descriptor_does_not_copy_unrelated_repository_files(tmp_path, monkeypatch):
    from datamimic_ce.authoring.adapters import bounded_executor

    def refuse_copy(*args):
        pytest.fail("a resource-free descriptor must not snapshot the host repository")

    monkeypatch.setattr(bounded_executor, "_snapshot_workspace", refuse_copy)
    (tmp_path / "unrelated-file").write_text("unrelated host repository data")
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=_XML))
    assert result.ok, result.diagnostics


@pytest.mark.parametrize("resource", ["../outside.csv", "/private/tmp/outside.csv", r"..\outside.csv"])
def test_workspace_refuses_escaping_file_source(tmp_path, resource):
    # Behavior change (#859): the located I605 refusal replaces the generic environment failure.
    xml = f'<setup><generate name="rows" source="{resource}"/></setup>'
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))
    assert not result.ok
    (diagnostic,) = result.diagnostics
    assert diagnostic.code is IssueCode.PARSER_VALIDATION_FAILED
    assert diagnostic.message == (
        "Source 'outside.csv' is an absolute path."
        if resource.startswith("/")
        else "Source 'outside.csv' is a path that leaves the project with '..'."
    )
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.attribute) == (
        "model.xml",
        1,
        "source",
    )


def test_snapshot_bounds_are_enforced_without_relaxing_pure_mode(tmp_path, monkeypatch):
    from datamimic_ce.authoring.adapters import bounded_executor

    monkeypatch.setattr(bounded_executor, "_MAX_WORKSPACE_FILE_BYTES", 1)
    (tmp_path / "rows.csv").write_text("id\n1\n")
    xml = '<setup><generate name="rows" source="rows.csv"/></setup>'
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.ENVIRONMENT


def test_snapshot_reads_file_identity_instead_of_windows_cached_entry_stat(tmp_path, monkeypatch):
    from contextlib import contextmanager

    from datamimic_ce.authoring.adapters import bounded_executor

    source = tmp_path / "workspace"
    source.mkdir()
    resource = source / "rows.csv"
    content = b"id\n1\n2\n"
    resource.write_bytes(content)
    original_scandir = os.scandir

    class WindowsCachedEntry:
        def __init__(self, entry):
            self.name = entry.name
            self.entry = entry

        def stat(self, *, follow_symlinks):
            actual = self.entry.stat(follow_symlinks=follow_symlinks)
            fields = list(actual)
            fields[1] = fields[2] = fields[3] = 0
            return os.stat_result(
                fields,
                {
                    "st_atime_ns": actual.st_atime_ns,
                    "st_mtime_ns": actual.st_mtime_ns,
                    "st_ctime_ns": actual.st_ctime_ns,
                },
            )

    @contextmanager
    def windows_cached_scandir(path):
        with original_scandir(path) as entries:
            yield (WindowsCachedEntry(entry) for entry in entries)

    monkeypatch.setattr(os, "scandir", windows_cached_scandir)
    bounded_executor._snapshot_workspace(source, tmp_path / "snapshot")
    assert (tmp_path / "snapshot" / "rows.csv").read_bytes() == content
    assert resource.read_bytes() == content


def test_snapshot_rejects_file_replaced_between_stat_and_open(tmp_path, monkeypatch):
    from datamimic_ce.authoring.adapters import bounded_executor

    source = tmp_path / "workspace"
    source.mkdir()
    resource = source / "rows.csv"
    resource.write_text("id\n1\n")
    original_open = os.open
    replaced = False

    def racing_open(path, flags, *args, **kwargs):
        nonlocal replaced
        if Path(path).name == "rows.csv" and not replaced:
            replaced = True
            previous = tmp_path / "previous-rows.csv"
            # Keep the old inode alive so replacement cannot reuse its identity.
            resource.rename(previous)
            resource.write_text("id\n2\n")
            before, after = previous.stat(), resource.stat()
            assert (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", racing_open)
    with pytest.raises(ValueError, match="changed before opening"):
        bounded_executor._snapshot_workspace(source, tmp_path / "snapshot")
    assert replaced


def test_missing_memstore_product_remains_keyerror_and_structured_across_child(tmp_path):
    import pickle

    from datamimic_ce.engine.io.memstore import Memstore
    from datamimic_ce.errors import MissingMemstoreProductError
    from datamimic_ce.errors.codes import ErrorCode

    with pytest.raises(KeyError) as caught:
        Memstore("mem").get_data_by_type("missing")
    error = caught.value
    assert isinstance(error, MissingMemstoreProductError)
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is MissingMemstoreProductError
    assert restored.product_type == "missing" and restored.code is ErrorCode.INVALID_SOURCE
    assert isinstance(restored.__cause__, KeyError)
    xml = '<setup><memstore id="mem"/><generate name="rows" source="mem" type="missing" count="1"/></setup>'
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CHILD_EXECUTION
    assert "missing" not in result.diagnostics[0].message


def test_inline_file_source_cannot_escape_private_workspace():
    # Behavior change (#859): the located I605 refusal replaces the generic environment failure.
    result = CeBoundedExecutor().execute(
        BoundedExecutionRequest(xml='<setup><generate name="rows" source="/private/tmp/outside.csv"/></setup>')
    )
    (diagnostic,) = result.diagnostics
    assert diagnostic.code is IssueCode.PARSER_VALIDATION_FAILED
    assert diagnostic.message == "Source 'outside.csv' is an absolute path."
    assert diagnostic.location is not None
    assert (diagnostic.location.file, diagnostic.location.line, diagnostic.location.attribute) == (
        "model.xml",
        1,
        "source",
    )


def test_bounded_transformer_forces_read_only_after_profile_resolution(tmp_path):
    from datamimic_ce.authoring.adapters.dryrun import neutralize_for_dry_run
    from datamimic_ce.authoring.adapters.generation_planning import CapturePlan
    from datamimic_ce.engine.dsl.api import DatabaseStatement, DescriptorParser, MongoDBStatement

    xml = (
        '<setup><database id="db" dbms="postgresql" host="localhost" port="5432" database="test" '
        'user="test" password="test"/><mongodb id="mongo" host="localhost" port="27017" database="test"/></setup>'
    )
    root = DescriptorParser.parse_xml(xml, tmp_path / "model.xml", None, "production", profile_loader=lambda *_: {})
    clients = [
        statement for statement in root.sub_statements if isinstance(statement, (DatabaseStatement, MongoDBStatement))
    ]
    assert len(clients) == 2 and all(not statement.model.read_only for statement in clients)
    neutralize_for_dry_run(root, plan=CapturePlan(2, allow_side_effects=False))
    assert all(statement.model.read_only for statement in clients)


def test_real_sqlite_source_failure_keeps_ce_identity_in_private_child(tmp_path):
    import sqlite3

    from datamimic_ce.errors.codes import IssueCode

    (tmp_path / "db").mkdir()
    connection = sqlite3.connect(tmp_path / "db" / "database.sqlite")
    connection.execute("CREATE TABLE present (id INTEGER)")
    connection.close()
    xml = (
        '<setup><database id="db" dbms="sqlite" database="database"/>'
        '<generate name="rows" source="db" count="1" '
        'selector="SELECT private_column FROM absent"/></setup>'
    )
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))
    assert not result.ok
    assert result.diagnostics[0].code is IssueCode.OPERATION_EXECUTION_FAILED
    assert "private_column" not in result.diagnostics[0].message
    assert str(tmp_path) not in result.diagnostics[0].message


def test_sqlite_include_writer_does_not_replace_parent_fixture_binding(tmp_path):
    import sqlite3
    from contextlib import closing

    fixtures = Path(__file__).parent / "fixtures"
    xml = (fixtures / "sqlite_shadow_entry.xml").read_text(encoding="utf-8")
    (tmp_path / "sqlite_shadow_step.xml").write_bytes((fixtures / "sqlite_shadow_step.xml").read_bytes())
    (tmp_path / "db").mkdir()
    database = tmp_path / "db" / "reference.sqlite"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE customers (id INTEGER PRIMARY KEY)")
        connection.execute("INSERT INTO customers VALUES (99)")

    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))

    assert result.ok, result.diagnostics
    assert result.captured.get("generated_summary").rows == ({"total": 1},)
    assert result.captured.get("reference_summary").rows == ({"total": 99},)
    assert not (database.parent / "generated.sqlite").exists()


def test_child_crash_is_typed_and_does_not_wait_for_timeout(tmp_path):
    (tmp_path / "crash.py").write_text("import os\nos._exit(17)\n")
    started = time.monotonic()
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(
        BoundedExecutionRequest(
            xml='<setup><execute uri="crash.py"/></setup>', allow_side_effects=True, timeout_seconds=20
        )
    )
    assert time.monotonic() - started < 15
    assert not result.ok
    # Windows too: taskkill fails on the child that already exited, which is no cleanup failure.
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CHILD_CRASH
    assert result.diagnostics[0].actual["exit_code"] == 17


@pytest.mark.skipif(os.name == "nt", reason="Windows reports the cleanup diagnostic for a crashed child")
def test_child_crash_names_what_the_child_wrote_to_stderr(monkeypatch):
    import subprocess

    from datamimic_ce.authoring.adapters import bounded_executor

    # The child suppresses fd 2 while it runs a descriptor, so a crash outside that scope is simulated.
    crash = "import sys; sys.stderr.write('boom: cannot open table\\n'); sys.exit(1)"
    popen = subprocess.Popen
    monkeypatch.setattr(
        bounded_executor.subprocess, "Popen", lambda command, **kwargs: popen([sys.executable, "-c", crash], **kwargs)
    )
    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CHILD_CRASH
    assert "boom: cannot open table" in result.diagnostics[0].actual["stderr_tail"]


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"", ""),
        (b"short failure\n", "short failure"),
        (b"first\n" + b"x" * 10_000 + b"\nlast line\n", "last line"),
        (b"bad \xff\xfe byte\x1b[31m red\n", "bad"),
    ],
    ids=["empty", "short", "longer-than-limit", "non-utf8-and-control"],
)
def test_stderr_excerpt_is_bounded_and_decoded_safely(tmp_path, content, expected):
    from datamimic_ce.authoring.adapters.bounded_executor import _STDERR_EXCERPT_CHARS, _stderr_excerpt

    path = tmp_path / "stderr.log"
    path.write_bytes(content)
    excerpt = _stderr_excerpt(path)
    assert expected in excerpt
    assert len(excerpt) < _STDERR_EXCERPT_CHARS + 100
    assert "\x1b" not in excerpt
    assert "first" not in excerpt
    assert _stderr_excerpt(tmp_path / "missing.log") == ""


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain",
        "\n\n  lead",
        "trail \n\x1b\n",
        "\x00\n \x7f\x9f",
        "in\x1bner\nkept",
        "\n a \x1b b \n",
        " nbsp",
        "a" + "\x1b" * 4000 + "b",
    ],
    ids=[
        "empty",
        "none",
        "leading",
        "trailing",
        "controls-only",
        "inner",
        "both-edges",
        "latin1-space",
        "long-inner-run",
    ],
)
def test_edge_strip_matches_the_original_anchored_alternation(text):
    import re

    from datamimic_ce.authoring.adapters.bounded_executor import _CONTROL_CHARACTERS

    alternation = r"\A[\x00-\x20\x7f-\x9f]+|[\x00-\x20\x7f-\x9f]+\Z"
    assert text.strip(_CONTROL_CHARACTERS) == re.sub(alternation, "", text)


class _FakeJob:
    """Counts what the Windows job object would count; each terminate call records itself."""

    def __init__(self, counts):
        self._counts = list(counts)
        self.terminations = 0

    def terminate(self):
        self.terminations += 1

    def process_ids(self):
        return ()

    def active_processes(self):
        return self._counts.pop(0) if len(self._counts) > 1 else self._counts[0]


@pytest.mark.parametrize(
    ("leader_stops", "counts", "error"),
    [
        (True, [0], None),  # the job holds no process after the stop
        (True, [2, 1, 0], None),  # survivors stop after the stop is repeated
        (True, [1], "1 process\\(es\\) of the bounded tree did not stop"),  # negative control: a worker survives
        (False, [0], "bounded process tree could not be reaped"),  # negative control: the leader still runs
    ],
)
def test_windows_cleanup_succeeds_only_when_the_job_counts_no_process(monkeypatch, leader_stops, counts, error):
    """The proof is the job's own count: no captured pid list and no taskkill exit code decide it."""
    import subprocess
    from contextlib import nullcontext
    from types import SimpleNamespace

    from datamimic_ce.authoring.adapters import bounded_executor

    def wait_leader(timeout):
        if not leader_stops:
            raise subprocess.TimeoutExpired("python", timeout)
        return 1

    job = _FakeJob(counts)
    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))

    with nullcontext() if error is None else pytest.raises(OSError, match=error):
        bounded_executor._terminate_process_tree(SimpleNamespace(pid=1, wait=wait_leader), job)

    assert job.terminations >= 1


def test_windows_cleanup_waits_for_each_job_member_to_end(monkeypatch):
    """Negative control: the job counts none, but a member's own handle is not signalled yet, so cleanup fails."""
    import os
    from types import SimpleNamespace

    import psutil

    from datamimic_ce.authoring.adapters import bounded_executor

    job = _FakeJob([0])
    job.process_ids = lambda: (os.getpid(),)
    waited = []

    def still_exiting(procs, timeout):
        waited.append([proc.pid for proc in procs])
        return [], procs

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(psutil, "wait_procs", still_exiting)
    with pytest.raises(OSError, match="1 process\\(es\\) of the bounded tree did not stop"):
        bounded_executor._terminate_process_tree(SimpleNamespace(pid=1, wait=lambda timeout: 0), job)
    assert waited == [[os.getpid()]]


def test_a_job_member_appearing_between_stops_is_waited_on_by_handle(monkeypatch):
    """A process spawned after the first listing and before the second is not missed by the handle wait."""
    from types import SimpleNamespace

    import psutil

    from datamimic_ce.authoring.adapters import bounded_executor

    job = _FakeJob([2, 0])  # two stops: the job still counts a process after the first
    listings = iter([(111,), (111, 222), (111, 222), (111, 222)])
    job.process_ids = lambda: next(listings)
    waited = []

    def remember(procs, timeout):
        waited.append([proc.pid for proc in procs])
        return procs, []  # every member ends, so only the recorded wait proves the late pid was included

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(pid=pid))
    monkeypatch.setattr(psutil, "wait_procs", remember)

    bounded_executor._terminate_process_tree(SimpleNamespace(pid=1, wait=lambda timeout: 0), job)

    assert job.terminations == 2
    assert waited == [[111, 222]]  # the late member is in the handle wait, not only the first snapshot


@pytest.mark.parametrize(
    ("platform", "seconds_left", "locked_reads", "outcome"),
    [
        ("nt", 30, 2, "read"),  # a scanner holds the just-renamed reply for a moment: read once it lets go
        ("nt", -1, 1, PermissionError),  # negative control: the deadline has passed
        ("posix", 30, 1, PermissionError),  # negative control: no such transient lock outside Windows
    ],
)
def test_a_reply_held_open_for_a_moment_on_windows_is_read_until_the_deadline(
    tmp_path, monkeypatch, platform, seconds_left, locked_reads, outcome
):
    import time
    from pathlib import Path
    from types import SimpleNamespace

    from datamimic_ce.authoring.adapters import bounded_executor

    reply = tmp_path / "reply.pickle"
    reply.write_bytes(b"evidence")
    real_open = Path.open
    attempts = []

    def held(self, *args, **kwargs):
        attempts.append(self.name)
        if len(attempts) <= locked_reads:
            raise PermissionError(13, "Permission denied")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name=platform))
    monkeypatch.setattr(Path, "open", held)
    deadline = time.monotonic() + seconds_left

    if outcome == "read":
        assert bounded_executor._read_reply(reply, deadline) == b"evidence"
        assert len(attempts) == locked_reads + 1
    else:
        with pytest.raises(outcome):
            bounded_executor._read_reply(reply, deadline)
        assert len(attempts) == 1


@pytest.mark.parametrize("deadline_seconds", [60, 0.03])
def test_a_persistently_locked_reply_surfaces_the_real_error_within_a_short_window(
    tmp_path, monkeypatch, deadline_seconds
):
    """Negative control: a genuine permission problem is not hidden by retries until the request deadline."""
    import time
    from pathlib import Path
    from types import SimpleNamespace

    from datamimic_ce.authoring.adapters import bounded_executor

    reply = tmp_path / "reply.pickle"
    reply.write_bytes(b"evidence")
    real_open = Path.open
    attempts = []

    def always_locked(self, *args, **kwargs):
        attempts.append(self.name)
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(Path, "open", always_locked)
    started = time.monotonic()
    with pytest.raises(PermissionError, match="Permission denied"):
        bounded_executor._read_reply(reply, started + deadline_seconds)
    elapsed = time.monotonic() - started

    assert len(attempts) >= 2  # the brief sharing violation was retried
    assert elapsed < 2.0  # but not until a 60-second request deadline, nor past a 30 ms one by much


@pytest.mark.parametrize("winerror", [32, 5])
def test_sharing_violation_and_access_denied_share_the_same_bounded_retry(tmp_path, monkeypatch, winerror):
    """Decision: PermissionError is retried for 0.5 s without inspecting winerror 32 versus 5."""
    import time
    from pathlib import Path
    from types import SimpleNamespace

    from datamimic_ce.authoring.adapters import bounded_executor

    reply = tmp_path / "reply.pickle"
    reply.write_bytes(b"evidence")
    real_open = Path.open
    attempts = []

    def held_once(self, *args, **kwargs):
        attempts.append(winerror)
        if len(attempts) == 1:
            raise PermissionError(winerror, "native access failure")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(Path, "open", held_once)

    assert bounded_executor._read_reply(reply, time.monotonic() + 30) == b"evidence"
    assert attempts == [winerror, winerror]  # both native codes take the same bounded retry path


def test_an_oversized_reply_is_refused_before_it_is_read(tmp_path, monkeypatch):
    import time

    from datamimic_ce.authoring.adapters import bounded_executor

    reply = tmp_path / "reply.pickle"
    reply.write_bytes(b"12345")
    monkeypatch.setattr(bounded_executor, "MAX_REPLY_BYTES", 4)
    with pytest.raises(OSError, match="too large"):
        bounded_executor._read_reply(reply, time.monotonic() + 30)


def test_windows_cleanup_without_a_job_fails_closed(monkeypatch):
    from types import SimpleNamespace

    from datamimic_ce.authoring.adapters import bounded_executor

    monkeypatch.setattr(bounded_executor, "os", SimpleNamespace(name="nt"))
    with pytest.raises(OSError, match="no job object"):
        bounded_executor._terminate_process_tree(SimpleNamespace(pid=1, wait=lambda timeout: 0), None)


def test_process_cleanup_failure_blocks_success_after_actual_reap(tmp_path, monkeypatch):
    from datamimic_ce.authoring.adapters import bounded_executor

    original = bounded_executor._terminate_process_tree

    def failed_cleanup(process, job):
        original(process, job)
        raise OSError("cleanup verification failed")

    monkeypatch.setattr(bounded_executor, "_terminate_process_tree", failed_cleanup)
    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CLEANUP


def test_workspace_cleanup_failure_blocks_success_after_actual_removal(monkeypatch):
    import tempfile

    original = tempfile.TemporaryDirectory.cleanup

    def failed_cleanup(directory):
        original(directory)
        raise OSError("cleanup verification failed")

    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", failed_cleanup)
    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CLEANUP


def test_workspace_cleanup_failure_names_the_locked_path_and_the_os_error(monkeypatch):
    import shutil
    import tempfile

    created = []

    def locked(directory):
        created.append(directory.name)
        raise PermissionError(13, "The process cannot access the file", str(Path(directory.name) / "locked.txt"))

    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", locked)
    result = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    for name in created:
        shutil.rmtree(name, ignore_errors=True)
    [diagnostic] = result.diagnostics
    assert diagnostic.code is AuthoringSystemDiagnosticCode.CLEANUP
    assert diagnostic.location is not None and diagnostic.location.file == "locked.txt"
    assert diagnostic.actual == {"errno": 13, "type": "PermissionError", "reason": "The process cannot access the file"}


def test_unique_reference_exhaustion_keeps_category_in_private_child(tmp_path):
    import sqlite3

    (tmp_path / "db").mkdir()
    with sqlite3.connect(tmp_path / "db" / "database.sqlite") as connection:
        connection.execute("CREATE TABLE items (id INTEGER)")
        connection.executemany("INSERT INTO items VALUES (?)", [(1,), (2,), (3,), (4,)])
    xml = (
        '<setup rngSeed="7"><database id="db" dbms="sqlite" database="database"/>'
        '<generate name="rows" count="5" pageSize="2"><condition><if condition="True">'
        '<reference name="fk" source="db" sourceType="items" sourceKey="id" unique="true"/>'
        "</if></condition></generate></setup>"
    )
    result = CeBoundedExecutor(AuthoringWorkspaceContext(tmp_path)).execute(BoundedExecutionRequest(xml=xml))
    assert not result.ok
    diagnostic = result.diagnostics[0]
    assert diagnostic.code is AuthoringSystemDiagnosticCode.CHILD_EXECUTION


@pytest.mark.parametrize("primary", [RuntimeError("primary failure"), KeyboardInterrupt()])
def test_workspace_cleanup_preserves_primary_exception_after_actual_removal(monkeypatch, primary):
    import tempfile

    original = tempfile.TemporaryDirectory.cleanup
    removed = []

    def failed_cleanup(directory):
        original(directory)
        removed.append(Path(directory.name))
        raise OSError("cleanup verification failed")

    def failed_child(*args):
        raise primary

    monkeypatch.setattr(tempfile.TemporaryDirectory, "cleanup", failed_cleanup)
    monkeypatch.setattr(CeBoundedExecutor, "_execute_child", failed_child)
    with pytest.raises(type(primary)) as caught:
        CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert caught.value is primary
    assert len(removed) == 1
    assert not removed[0].exists()


@pytest.mark.parametrize("primary", [RuntimeError("primary failure"), KeyboardInterrupt()])
def test_process_cleanup_preserves_primary_exception_after_actual_reap(monkeypatch, primary):
    from datamimic_ce.authoring.adapters import bounded_executor

    original = bounded_executor._terminate_process_tree
    reaped = []

    def failed_cleanup(process, job):
        original(process, job)
        reaped.append(process)
        raise OSError("cleanup verification failed")

    def failed_decode(*args):
        raise primary

    monkeypatch.setattr(bounded_executor, "_terminate_process_tree", failed_cleanup)
    monkeypatch.setattr(bounded_executor, "_decode_reply", failed_decode)
    with pytest.raises(type(primary)) as caught:
        CeBoundedExecutor().execute(BoundedExecutionRequest(xml=_XML))
    assert caught.value is primary
    assert len(reaped) == 1
    assert reaped[0].poll() is not None
