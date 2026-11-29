"""Windows CI exercises real kernel handles and reparse-point containment."""

import os
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from datamimic_ce.authoring.adapters import bounded_executor
from datamimic_ce.authoring.adapters.bounded_executor import (
    CeBoundedExecutor,
    _start_process_tree,
    _terminate_process_tree,
)
from datamimic_ce.authoring.adapters.windows_snapshot import WindowsSnapshotRoot
from datamimic_ce.authoring.domain.diagnostics import AuthoringSystemDiagnosticCode
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="requires actual Windows kernel handles")

_SLEEP = "import time; time.sleep(60)"


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _descendants(pid: int) -> set[int]:
    """What a parent-link walk from the leader finds, as the cleanup before the job object did."""
    try:
        return {child.pid for child in psutil.Process(pid).children(recursive=True)}
    except psutil.NoSuchProcess:
        return set()


def _pids(path: Path) -> list[int]:
    return [int(line) for line in path.read_text().split()] if path.exists() else []


def _wait_for(condition, seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "the probe process did not start in time"
        time.sleep(0.02)


def test_a_worker_left_behind_by_an_exited_leader_is_stopped_and_proven_gone(tmp_path):
    """The leader exits first: a walk from it finds nothing, yet the job still counts the orphan and stops it."""
    marker = tmp_path / "orphan.pid"
    script = (
        "import subprocess,sys;from pathlib import Path;"
        f"p=subprocess.Popen([sys.executable,'-c',{_SLEEP!r}]);Path({str(marker)!r}).write_text(str(p.pid))"
    )
    process, job = _start_process_tree(subprocess.Popen, [sys.executable, "-c", script], kill_on_close=True)
    assert job is not None
    try:
        process.wait(timeout=30)
        (orphan,) = _pids(marker)
        assert _alive(orphan)
        assert orphan not in _descendants(process.pid)  # the empty capture the review describes
        assert job.active_processes() >= 1  # the criterion can fail: the job counts the orphan before the stop
        assert orphan in job.process_ids()

        _terminate_process_tree(process, job)

        assert job.active_processes() == 0
        assert not _alive(orphan)
    finally:
        job.close()
        for pid in _pids(marker):
            if _alive(pid):
                psutil.Process(pid).kill()


def test_grandchildren_started_until_the_stop_are_all_stopped(tmp_path):
    """A child keeps starting grandchildren; every one, including one started during the stop, ends."""
    marker = tmp_path / "grandchildren.pid"
    script = (
        "import subprocess,sys;from pathlib import Path\n"
        f"marker=Path({str(marker)!r})\n"
        "while True:\n"
        f"    p=subprocess.Popen([sys.executable,'-c',{_SLEEP!r}])\n"
        "    with marker.open('a') as f: f.write(f'{p.pid}\\n')\n"
    )
    process, job = _start_process_tree(subprocess.Popen, [sys.executable, "-c", script], kill_on_close=True)
    assert job is not None
    try:
        _wait_for(lambda: len(_pids(marker)) >= 3)

        _terminate_process_tree(process, job)

        assert job.active_processes() == 0
        started = _pids(marker)
        assert len(started) >= 3 and not [pid for pid in started if _alive(pid)]
    finally:
        job.close()
        for pid in _pids(marker):
            if _alive(pid):
                psutil.Process(pid).kill()


def test_closing_the_job_without_a_stop_ends_the_tree_and_is_idempotent(tmp_path):
    """A parent that dies cannot leave the tree running: kill-on-close ends it when the handle closes."""
    marker = tmp_path / "held.pid"
    script = (
        "import subprocess,sys;from pathlib import Path;"
        f"p=subprocess.Popen([sys.executable,'-c',{_SLEEP!r}]);Path({str(marker)!r}).write_text(str(p.pid));"
        f"{_SLEEP}"
    )
    process, job = _start_process_tree(subprocess.Popen, [sys.executable, "-c", script], kill_on_close=True)
    assert job is not None
    try:
        _wait_for(lambda: bool(_pids(marker)))
        (held,) = _pids(marker)
        assert _alive(held)
        job.close()  # no terminate: this is what happens when the parent itself crashes
        _wait_for(lambda: not _alive(held) and not _alive(process.pid), 10)
        job.close()  # cleanup may reach the same handle again
    finally:
        job.close()
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        for pid in _pids(marker):
            if _alive(pid):
                psutil.Process(pid).kill()


def test_a_child_that_cannot_join_a_job_never_runs_and_is_reported(monkeypatch):
    started: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen

    def recorded(command, **options):
        process = real_popen(command, **options)
        started.append(process)
        return process

    def refused(self, pid):
        raise OSError("access denied")

    monkeypatch.setattr(bounded_executor.subprocess, "Popen", recorded)
    monkeypatch.setattr(bounded_executor._WindowsJob, "assign", refused)

    result = CeBoundedExecutor().execute(
        BoundedExecutionRequest(xml='<setup><generate name="rows" count="1"/></setup>')
    )

    assert not result.ok
    assert result.diagnostics[0].code is AuthoringSystemDiagnosticCode.CHILD_CRASH
    assert result.diagnostics[0].message == "Bounded child could not start."
    (process,) = started
    assert process.poll() is not None  # killed while still suspended


def test_native_file_handle_matches_retained_workspace_identity(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    resource = root / "rows.csv"
    resource.write_text("id\n1\n")
    with WindowsSnapshotRoot(root) as ownership:
        ownership.validate_directory(root)
        descriptor = os.open(resource, os.O_RDONLY)
        try:
            ownership.validate_file(descriptor, resource)
        finally:
            os.close(descriptor)


def test_native_file_handle_outside_root_is_rejected_before_read(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside.csv"
    outside.write_text("private")
    with WindowsSnapshotRoot(root) as ownership:
        descriptor = os.open(outside, os.O_RDONLY)
        try:
            with pytest.raises(ValueError, match="outside"):
                ownership.validate_file(descriptor, root / "rows.csv")
        finally:
            os.close(descriptor)


def test_replaced_root_path_cannot_rebind_retained_root_identity(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    with WindowsSnapshotRoot(root) as ownership:
        root.rename(tmp_path / "original")
        root.mkdir()
        with pytest.raises(ValueError, match="identity changed"):
            ownership.validate_directory(root)


def test_native_junction_cannot_redirect_workspace_reads(tmp_path):
    root = tmp_path / "workspace"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "rows.csv").write_text("private")
    junction = root / "redirect"
    subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(outside)], check=True, capture_output=True)
    try:
        with WindowsSnapshotRoot(root) as ownership:
            with pytest.raises(ValueError, match="reparse"):
                ownership.validate_directory(junction)
            descriptor = os.open(junction / "rows.csv", os.O_RDONLY)
            try:
                with pytest.raises(ValueError, match="outside"):
                    ownership.validate_file(descriptor, junction / "rows.csv")
            finally:
                os.close(descriptor)
    finally:
        os.rmdir(junction)
