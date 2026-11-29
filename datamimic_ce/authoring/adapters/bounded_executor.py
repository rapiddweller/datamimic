# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Private workspace and process ownership for one bounded CE execution."""

from __future__ import annotations

import ctypes
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from ctypes import wintypes
from hashlib import sha256
from itertools import islice
from pathlib import Path, PurePosixPath

import psutil
from lxml import etree
from pydantic import JsonValue, ValidationError

import datamimic_ce.authoring.adapters.dryrun as dryrun
from datamimic_ce.authoring.adapters.windows_snapshot import WindowsSnapshotRoot
from datamimic_ce.authoring.adapters.worker_messages import (
    EngineWarning,
    WorkerFailure,
    WorkerSuccess,
    facts_hint_chain,
)
from datamimic_ce.authoring.adapters.worker_reply import MAX_REPLY_BYTES, ReplyRefused, decode_worker_reply
from datamimic_ce.authoring.adapters.workspace import (
    MAX_RESOURCE_BYTES,
    AuthoringWorkspaceContext,
    _read_resource_file,
    _same_file,
)
from datamimic_ce.authoring.domain.capture import CapturedProducts
from datamimic_ce.authoring.domain.common import MAX_AUTHORING_MAX_COUNT
from datamimic_ce.authoring.domain.diagnostics import (
    AuthoringRuleId,
    AuthoringSystemDiagnosticCode,
    Diagnostic,
    DiagnosticLocation,
    DiagnosticPhase,
    diagnostic_location,
)
from datamimic_ce.authoring.domain.requests import (
    BoundedExecutionEvidence,
    BoundedExecutionRequest,
    BoundedExecutionStatus,
    PlannedOperation,
    ProjectFileDigest,
    SourceAccessEvidence,
)
from datamimic_ce.errors import DescriptorLocation, GeneratorConfigError, IssueCode, TaskConfigError
from datamimic_ce.errors.catalog import get_issue_definition

_MAX_WORKSPACE_BYTES = 256 * 1024 * 1024
_MAX_WORKSPACE_FILE_BYTES = MAX_RESOURCE_BYTES
_MAX_WORKSPACE_FILES = 2_000
_MAX_WORKSPACE_ENTRIES = 4_000
_MAX_WORKSPACE_DEPTH = 64
<<<<<<< Updated upstream
=======
# A sharing violation on the just-renamed reply is brief; a real permission problem must surface promptly.
_REPLY_SHARE_RETRY_SECONDS = 0.5
>>>>>>> Stashed changes


_STDERR_READ_BYTES = 4096
_STDERR_EXCERPT_CHARS = 800
_CONTROL_RUNS = r"[\x00-\x1f\x7f-\x9f]+"
# \x00-\x20 and \x7f-\x9f: the characters trimmed from both ends of the excerpt.
_CONTROL_CHARACTERS = (
    "\x00\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c\x0d\x0e\x0f"
    "\x10\x11\x12\x13\x14\x15\x16\x17\x18\x19\x1a\x1b\x1c\x1d\x1e\x1f\x20"
    "\x7f\x80\x81\x82\x83\x84\x85\x86\x87\x88\x89\x8a\x8b\x8c\x8d\x8e\x8f"
    "\x90\x91\x92\x93\x94\x95\x96\x97\x98\x99\x9a\x9b\x9c\x9d\x9e\x9f"
)


def _trim_control_edges(value: str) -> str:
    return value.strip(_CONTROL_CHARACTERS)


def _stderr_excerpt(path: Path) -> str:
    """The sanitized end of the child's stderr, or "" when there is none.

    Only the last bytes of the file are read. The excerpt is what the child itself printed: nothing is added,
    but a child that prints a secret or an input value passes it on, so the text is shown as written.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return ""
    try:
        size = os.fstat(descriptor).st_size
        os.lseek(descriptor, max(0, size - _STDERR_READ_BYTES), os.SEEK_SET)
        data = os.read(descriptor, _STDERR_READ_BYTES)
    except OSError:
        return ""
    finally:
        os.close(descriptor)
    text = str(data, "utf-8", "replace")
    # Runs of line breaks and control characters become one " | " separator, so the excerpt is one line.
    # No anchored regex for the edges: an alternation trips Sonar S5850, a grouped one S6395, a trailing run S8786.
    trimmed = _trim_control_edges(text)
    excerpt = re.sub(_CONTROL_RUNS, " | ", trimmed)
    if len(excerpt) > _STDERR_EXCERPT_CHARS:
        excerpt = "..." + excerpt[-_STDERR_EXCERPT_CHARS:]
    return excerpt


def _failure(
    code: AuthoringSystemDiagnosticCode,
    message: str,
    max_count: int,
    *,
    actual: JsonValue | None = None,
    location: DiagnosticLocation | None = None,
) -> BoundedExecutionEvidence:
    diagnostic = Diagnostic(
        code=code,
        phase=DiagnosticPhase.EVIDENCE,
        message=message,
        actual=actual,
        location=location,
        remediation="Repair the bounded descriptor or its workspace resources, then retry.",
    )
    return BoundedExecutionEvidence(
        status=BoundedExecutionStatus.FAILED, captured=CapturedProducts((), max_count), diagnostics=(diagnostic,)
    )


def _snapshot_workspace(source: Path, destination: Path) -> None:
    """Read bounded regular files without following links; verify opened identities."""
    file_count = 0
    entry_count = 0
    total_bytes = 0
    windows_root: WindowsSnapshotRoot | None = None
    destination.mkdir()

    def copy_file(source_path: Path, output_path: Path, before: os.stat_result, *, directory_fd: int | None) -> None:
        nonlocal file_count, total_bytes
        file_count += 1
        total_bytes += before.st_size
        if (
            file_count > _MAX_WORKSPACE_FILES
            or before.st_size > _MAX_WORKSPACE_FILE_BYTES
            or total_bytes > _MAX_WORKSPACE_BYTES
        ):
            raise ValueError("workspace exceeds bounded snapshot limits")
        data = _read_resource_file(
            source_path,
            before,
            max_bytes=_MAX_WORKSPACE_FILE_BYTES,
            directory_fd=directory_fd,
            windows_root=windows_root,
        )
        with output_path.open("xb") as output_file:
            output_file.write(data)

    def copy_directory(source_path: Path, output_path: Path, directory_fd: int | None = None, depth: int = 0) -> None:
        nonlocal entry_count
        if depth > _MAX_WORKSPACE_DEPTH:
            raise ValueError("workspace exceeds bounded directory depth")
        if windows_root is not None:
            windows_root.validate_directory(source_path)
        before = os.fstat(directory_fd) if directory_fd is not None else source_path.lstat()
        if not stat.S_ISDIR(before.st_mode):
            raise ValueError("workspace contains a symbolic link or non-directory root")
        with os.scandir(directory_fd if directory_fd is not None else source_path) as entries:
            remaining = _MAX_WORKSPACE_ENTRIES - entry_count
            bounded_entries = list(islice(entries, remaining + 1))
            if len(bounded_entries) > remaining:
                raise ValueError("workspace exceeds bounded entry count")
            for entry in sorted(bounded_entries, key=lambda item: item.name):
                entry_count += 1
                if entry_count > _MAX_WORKSPACE_ENTRIES:
                    raise ValueError("workspace exceeds bounded entry count")
                path = source_path / entry.name
                # Windows DirEntry.stat omits the file identity required by the opened-handle check.
                info = os.stat(
                    entry.name if directory_fd is not None else path,
                    dir_fd=directory_fd,
                    follow_symlinks=False,
                )
                output = output_path / entry.name
                if stat.S_ISREG(info.st_mode):
                    copy_file(path, output, info, directory_fd=directory_fd)
                elif stat.S_ISDIR(info.st_mode):
                    # Host Python environments are not model resources.
                    if depth == 0 and entry.name in {".venv", "venv"}:
                        continue
                    output.mkdir()
                    if os.name == "posix":
                        child_fd = os.open(
                            entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd
                        )
                        try:
                            if not _same_file(info, os.fstat(child_fd)):
                                raise ValueError("workspace directory was replaced")
                            copy_directory(path, output, child_fd, depth + 1)
                        finally:
                            os.close(child_fd)
                    else:
                        copy_directory(path, output, depth=depth + 1)
                else:
                    raise ValueError("workspace contains a symbolic link or special file")
        after = os.fstat(directory_fd) if directory_fd is not None else source_path.lstat()
        if not _same_file(before, after):
            raise ValueError("workspace directory changed during copying")

    if os.name == "posix":
        root_fd = os.open(source, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            copy_directory(source, destination, root_fd)
        finally:
            os.close(root_fd)
    else:
        with WindowsSnapshotRoot(source) as windows_root:
            copy_directory(source, destination)


_CREATE_SUSPENDED = 0x00000004
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_JOB_BASIC_ACCOUNTING = 1
_JOB_PROCESS_ID_LIST = 3
_JOB_EXTENDED_LIMITS = 9
_JOB_KILL_ON_CLOSE = 0x00002000
_ERROR_MORE_DATA = 234


class _JobBasicLimits(ctypes.Structure):
    """JOBOBJECT_BASIC_LIMIT_INFORMATION."""

    _fields_ = [
        ("per_process_user_time", ctypes.c_int64),
        ("per_job_user_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("minimum_working_set", ctypes.c_size_t),
        ("maximum_working_set", ctypes.c_size_t),
        ("active_process_limit", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority_class", wintypes.DWORD),
        ("scheduling_class", wintypes.DWORD),
    ]


class _JobExtendedLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only ``basic.flags`` is set."""

    _fields_ = [
        ("basic", _JobBasicLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory", ctypes.c_size_t),
        ("peak_job_memory", ctypes.c_size_t),
    ]


class _JobAccounting(ctypes.Structure):
    """JOBOBJECT_BASIC_ACCOUNTING_INFORMATION; only ``active`` is read."""

    _fields_ = [
        ("user_time", ctypes.c_int64),
        ("kernel_time", ctypes.c_int64),
        ("period_user_time", ctypes.c_int64),
        ("period_kernel_time", ctypes.c_int64),
        ("page_faults", wintypes.DWORD),
        ("total", wintypes.DWORD),
        ("active", wintypes.DWORD),
        ("terminated", wintypes.DWORD),
    ]


def _job_kernel() -> ctypes.CDLL:
    if sys.platform == "win32":
        return ctypes.WinDLL("kernel32", use_last_error=True)
    raise OSError("job objects require Windows")


def _job_error_code() -> int:
    if sys.platform == "win32":
        return ctypes.get_last_error()
    return 0


def _job_error() -> OSError:
    if sys.platform == "win32":
        return ctypes.WinError(ctypes.get_last_error())
    return OSError("job objects require Windows")


class _WindowsJob:
    """A Windows job object that holds the child and every process it starts.

    Windows puts each new process into its creator's job, also when the creator exits later, so the job still
    counts an orphaned worker or a grandchild started at the last moment. The job allows no breakaway.
    With ``kill_on_close`` the tree also ends when the handle closes, so a parent that crashes takes it along.
    """

    def __init__(self, *, kill_on_close: bool) -> None:
        kernel = _job_kernel()
        self._kernel = kernel
        self._handle: int | None = None
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        kernel.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.LPDWORD,
        )
        kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.CreateJobObjectW(None, None)
        if not handle:
            raise _job_error()
        self._handle = handle
        if kill_on_close:
            limits = _JobExtendedLimits()
            limits.basic.flags = _JOB_KILL_ON_CLOSE
            if not kernel.SetInformationJobObject(
                handle, _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ):
                error = _job_error()
                self.close()
                raise error

    def assign(self, pid: int) -> None:
        # The caller's Popen keeps its own handle open, so this pid cannot name a reused process.
        process = self._kernel.OpenProcess(_PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
        if not process:
            raise _job_error()
        try:
            if not self._kernel.AssignProcessToJobObject(self._handle, process):
                raise _job_error()
        finally:
            self._kernel.CloseHandle(process)

    def process_ids(self) -> tuple[int, ...]:
        capacity = 64
        while True:

            class _ProcessIdList(ctypes.Structure):
                _fields_ = [
                    ("assigned", wintypes.DWORD),
                    ("listed", wintypes.DWORD),
                    ("ids", ctypes.c_size_t * capacity),
                ]

            info = _ProcessIdList()
            if self._kernel.QueryInformationJobObject(
                self._handle, _JOB_PROCESS_ID_LIST, ctypes.byref(info), ctypes.sizeof(info), None
            ):
                return tuple(int(pid) for pid in info.ids[: info.listed])
            if _job_error_code() != _ERROR_MORE_DATA:
                raise _job_error()
            capacity *= 4

    def active_processes(self) -> int:
        info = _JobAccounting()
        if not self._kernel.QueryInformationJobObject(
            self._handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            raise _job_error()
        return int(info.active)

    def terminate(self) -> None:
        if not self._kernel.TerminateJobObject(self._handle, 1):
            raise _job_error()

    def close(self) -> None:
        """Release the handle once; without ``kill_on_close`` processes still in the job keep running."""
        handle, self._handle = self._handle, None
        if handle is not None:
            self._kernel.CloseHandle(handle)


def _start_process_tree(
    popen: Callable[..., subprocess.Popen[bytes]], command: list[str], *, kill_on_close: bool, **options: object
) -> tuple[subprocess.Popen[bytes], _WindowsJob | None]:
    """Start the child; on Windows it starts suspended and runs only once a job holds it."""
    if os.name != "nt":
        return popen(command, **options), None
    job = _WindowsJob(kill_on_close=kill_on_close)
    try:
        process = popen(command, creationflags=_CREATE_SUSPENDED, **options)
    except BaseException:
        job.close()
        raise
    try:
        job.assign(process.pid)
        psutil.Process(process.pid).resume()
    except BaseException as error:
        # Also on an interrupt between assign and resume: never leave a suspended child or an open job behind.
        try:
            with suppress(OSError):
                process.kill()
            with suppress(OSError, subprocess.TimeoutExpired):
                process.wait(timeout=5)
        finally:
            job.close()
        if isinstance(error, (OSError, psutil.Error)):
            raise OSError("the child process could not be held in a job object") from error
        raise
    return process, job


def _remember_members(job: _WindowsJob, members: dict[int, psutil.Process]) -> None:
    """Open each process the job lists now and keep it, so its handle can be waited on after the stop."""
    try:
        for pid in job.process_ids():
            if pid not in members:
                with suppress(psutil.NoSuchProcess):
                    members[pid] = psutil.Process(pid)
    except psutil.Error as error:
        raise OSError("bounded job members could not be opened") from error


def _terminate_process_tree(process: subprocess.Popen[bytes], job: _WindowsJob | None) -> None:
    """Stop every process of the child's tree and prove that none survives.

    POSIX kills the private process group. Windows terminates the job the child ran in from its start and
    then requires the job to count no live process: taskkill's exit code and a parent-link walk both missed
    a worker whose launcher had already exited.

    The job's count drops before a killed process has closed its handles, so cleanup also waits on the handle of
    each member (#765). The members are listed before and after every stop and accumulated. A process that starts
    after one listing and has fully exited before the next is still stopped and counted, but its handle is not
    waited on; that window is a few milliseconds and cannot be closed from outside the job.
    """
    members: dict[int, psutil.Process] = {}

    def stop_job(windows_job: _WindowsJob) -> None:
        _remember_members(windows_job, members)
        windows_job.terminate()
        _remember_members(windows_job, members)

    if os.name == "nt":
        if job is None:
            raise OSError("no job object holds the bounded process tree")
        stop_job(job)
    else:
        # macOS gives EPERM when no member of the group is alive but one is not reaped; a live member makes it succeed.
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGTERM)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=0.2)
        with suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, signal.SIGKILL)
    deadline = time.monotonic() + 1
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired as error:
        raise OSError("bounded process tree could not be reaped") from error
    if job is not None:
        # Terminate again until the job counts no process: one started during the first stop is killed too.
        while (active := job.active_processes()) > 0:
            if time.monotonic() >= deadline:
                raise OSError(f"{active} process(es) of the bounded tree did not stop")
            time.sleep(0.01)
            stop_job(job)
        try:
            _, alive = psutil.wait_procs(list(members.values()), timeout=max(0, deadline - time.monotonic()))
        except psutil.Error as error:
            raise OSError("bounded job members could not be reaped") from error
        if alive:
            raise OSError(f"{len(alive)} process(es) of the bounded tree did not stop")


def _read_reply(reply_file: Path, deadline: float) -> bytes:
    """Read the child's reply within the transport limit.

    On Windows another process, typically a virus scanner, can hold the reply open for a moment after the child
    renamed it into place; opening it then fails with a sharing violation. Such a read is retried with backoff for
    a short window, never past the caller's deadline. A persistent permission error then surfaces with its real
    exception instead of spinning for the whole request timeout.
    """
    retry_until = min(deadline, time.monotonic() + _REPLY_SHARE_RETRY_SECONDS) if os.name == "nt" else 0.0
    delay = 0.01
    while True:
        try:
            if reply_file.stat().st_size > MAX_REPLY_BYTES:
                raise _ReplyTooLarge("bounded child evidence is too large")
            with reply_file.open("rb") as reply:
                payload = reply.read(MAX_REPLY_BYTES + 1)
            break
        except PermissionError:
            now = time.monotonic()
            if os.name != "nt" or now >= retry_until or now >= deadline:
                raise
            time.sleep(min(delay, retry_until - now, deadline - now))
            delay = min(delay * 2, 0.16)
    if len(payload) > MAX_REPLY_BYTES:
        raise _ReplyTooLarge("bounded child evidence changed size")
    return payload


def _read_file_digests(
    paths: tuple[str, ...], request: BoundedExecutionRequest, workspace: Path
) -> tuple[ProjectFileDigest, ...]:
    """Hash each file the child read from the private copy; the run could not change those files."""
    private = AuthoringWorkspaceContext(workspace, request.descriptor_path)
    digests = []
    for path in paths:
        relative = PurePosixPath(path)
        digests.append(
            ProjectFileDigest(
                path=relative,
                sha256=sha256(private.read_resource_bytes(private.resolve_descriptor_path(relative))).hexdigest(),
            )
        )
    return tuple(digests)


def _warning_diagnostics(warnings: tuple[EngineWarning, ...]) -> tuple[Diagnostic, ...]:
    """Project the catalog warnings of the run (#404) with their structured positions."""
    return tuple(
        Diagnostic.from_issue(
            warning.code,
            phase=DiagnosticPhase.EVIDENCE,
            path=() if warning.location is None else ("script", warning.location[0], "line", warning.location[1]),
            location=(
                None
                if warning.location is None
                else DiagnosticLocation(script_file=warning.location[0], script_line=warning.location[1])
            ),
        )
        for warning in warnings
    )


_SHOWN_MESSAGE_LENGTH = 200


def _failed_assert(
    location: DescriptorLocation, request: BoundedExecutionRequest, entry: str, workspace: Path
) -> tuple[tuple[str | int, ...], str, str | None]:
    """Path, message and literal rule text of the failed <assert>, read from the raw file that ran. Only the
    attribute text of that file can prove a message literal: the runtime value of ``{name}`` has no braces."""
    from datamimic_ce.engine.dsl.api import AssertStatement, parse_xml_source

    file = location.descriptor_path or entry
    path: tuple[str | int, ...] = ("descriptor", entry) if file == entry else ("include", file)
    line: tuple[str | int, ...] = () if location.line is None else ("line", location.line)
    private = AuthoringWorkspaceContext(workspace, request.descriptor_path)
    try:
        root = parse_xml_source(request.xml if file == entry else private.read_project_file(PurePosixPath(file)))
        found = [item.get("message") for item in root.iter("assert") if item.sourceline == location.line]
    except (OSError, ValueError, etree.XMLSyntaxError):
        found = []
    if len(found) != 1 or location.line is None:
        shared = "An <assert> failed. The reported position matches more than one <assert>."
        return (*path, "assert", *line), shared if len(found) > 1 else "An <assert> failed.", None
    raw = found[0]
    rule = AssertStatement.literal_message(raw)
    if rule is not None and len(rule) > _SHOWN_MESSAGE_LENGTH:
        rule = rule[: _SHOWN_MESSAGE_LENGTH - 3] + "..."
    message = (
        "An <assert> failed."
        if rule is not None
        else "An <assert> failed. It has no message; add one to name the expected condition."
        if raw is None
        else "An <assert> failed. Its message is not shown: it contains {, } or __ and can hold a property value."
    )
    return (*path, "assert", *line), message, rule


class _ReplyTooLarge(OSError):
    """The reply file is above the transport limit, or grew while it was read."""


<<<<<<< Updated upstream
def _read_reply(reply_file: Path) -> bytes:
    if reply_file.stat().st_size > MAX_REPLY_BYTES:
        raise _ReplyTooLarge("bounded child evidence is too large")
    with reply_file.open("rb") as reply:
        payload = reply.read(MAX_REPLY_BYTES + 1)
    if len(payload) > MAX_REPLY_BYTES:
        raise _ReplyTooLarge("bounded child evidence changed size")
    return payload


=======
>>>>>>> Stashed changes
def _reply_products(message: WorkerSuccess, max_count: int) -> CapturedProducts:
    try:
        return dryrun._captured_products(message, max_count)
    except ValueError as error:
        raise ReplyRefused("reply capture evidence is inconsistent") from error


def _reply_smoke_diagnostics(message: WorkerSuccess) -> tuple[Diagnostic, ...]:
    try:
        return tuple(Diagnostic.model_validate(item) for item in message.smoke_diagnostics)
    except ValidationError as error:
        raise ReplyRefused("reply field success.smoke_diagnostics is malformed") from error


def _reply_file_digests(
    paths: tuple[str, ...], request: BoundedExecutionRequest, workspace: Path
) -> tuple[ProjectFileDigest, ...]:
    """An OSError (a file the run removed) stays an OSError; a path the private copy cannot hold is a refused reply."""
    try:
        return _read_file_digests(paths, request, workspace)
    except ValueError as error:
        raise ReplyRefused("reply names a file outside the private workspace") from error


def _decode_reply(payload: bytes, request: BoundedExecutionRequest, workspace: Path) -> BoundedExecutionEvidence:
    """Only a refused reply becomes a serialization diagnostic; any other error is a defect and propagates."""
    try:
        return _reply_evidence(decode_worker_reply(payload, max_count=request.max_count), request, workspace)
    except ReplyRefused as refused:
        # The reason is the decoder's structural text, never reply content.
        return _failure(
            AuthoringSystemDiagnosticCode.SERIALIZATION,
            "Bounded child returned invalid capture evidence.",
            request.max_count,
            actual={"reason": refused.reason},
        )


def _reply_evidence(
    message: WorkerSuccess | WorkerFailure, request: BoundedExecutionRequest, workspace: Path
) -> BoundedExecutionEvidence:
    if isinstance(message, WorkerFailure):
        user_error = message.user_error
        issue_code = None if user_error is None else user_error.issue_code
        location = (
            None if user_error is None or user_error.location is None else user_error.location.descriptor_location()
        )
        entry = request.descriptor_path.as_posix()
        if location is not None and issue_code is IssueCode.TASK_ASSERT_FAILED:
            assert_path, text, rule = _failed_assert(location, request, entry, workspace)
            return BoundedExecutionEvidence(
                status=BoundedExecutionStatus.STOPPED_BY_ASSERT,
                captured=(
                    _reply_products(message.stopped_capture, request.max_count)
                    if message.stopped_capture is not None
                    else CapturedProducts((), request.max_count)
                ),
                diagnostics=(
                    Diagnostic.from_issue(
                        issue_code,
                        phase=DiagnosticPhase.EVIDENCE,
                        message=text,
                        remediation="Change the data or the model so that every row meets the condition, or "
                        "correct the condition. The run stops at the first failed <assert>, as datamimic run does.",
                        location=diagnostic_location(location),
                        path=assert_path,
                        expected=rule,
                    ),
                    # No stopped capture: the completed products hold a value Build cannot capture.
                    *(
                        ()
                        if message.stopped_capture is not None
                        else (
                            Diagnostic(
                                code=AuthoringSystemDiagnosticCode.CHILD_EXECUTION,
                                phase=DiagnosticPhase.EVIDENCE,
                                message="Build cannot capture the products that completed before the failed <assert>.",
                                remediation="Repair the reported runtime input or workspace configuration.",
                                path=("descriptor", entry),
                            ),
                        )
                    ),
                    *_warning_diagnostics(message.engine_warnings),
                ),
                source_accesses=tuple(
                    SourceAccessEvidence(source_type=source_type, requests=count)
                    for source_type, count in message.source_accesses
                ),
                files=_reply_file_digests(message.read_files, request, workspace),
            )
        definition = get_issue_definition(issue_code) if issue_code is not None else None
        path: tuple[str, ...] = message.policy_path or ("descriptor", entry)
        if location is not None:
            # A failure inside an included step names that step (its literal workspace uri), not the entry.
            if location.descriptor_path is not None and location.descriptor_path != entry:
                path = ("include", location.descriptor_path)
            path += (location.element_tag,)
            if location.attribute is not None:
                path += (location.attribute,)
        constructor_reason = (
            user_error.constructor_reason
            if user_error is not None and issubclass(user_error.registered_type, GeneratorConfigError)
            else None
        )
        kept_rows = (
            user_error.kept_rows
            if user_error is not None and issubclass(user_error.registered_type, TaskConfigError)
            else None
        )
        # The limit is Build's own number, so the message can name it.
        over_limit = issue_code is IssueCode.TASK_TOTAL_ROW_BUDGET_EXCEEDED
        reason = (
            f"The generated rows of all products together exceed the Build limit {request.max_count}; the Build "
            f"ceiling is {MAX_AUTHORING_MAX_COUNT}."
            if over_limit
            else constructor_reason
            if constructor_reason is not None
            else user_error.build_reason
            if user_error is not None
            else None
        )
        diagnostic = Diagnostic(
            code=issue_code
            or (
                AuthoringRuleId.SIDE_EFFECT if message.policy_refusal else AuthoringSystemDiagnosticCode.CHILD_EXECUTION
            ),
            phase=DiagnosticPhase.POLICY if message.policy_refusal else DiagnosticPhase.EVIDENCE,
            message=(
                reason
                if reason is not None
                else definition.cause
                if definition is not None
                else message.message
                if message.policy_refusal
                else "Bounded CE execution failed."
            ),
            remediation=(
                "Correct the generator parameters using the supported values and bounds in this diagnostic."
                if constructor_reason is not None
                else dryrun._runtime_hint(facts_hint_chain(message.error))
                if message.error
                # The worker's hint for an untyped error is static text chosen by its type.
                else message.fix_hint
            ),
            location=(
                DiagnosticLocation(script_file=message.script_file, script_line=message.script_line)
                if message.script_line is not None
                else diagnostic_location(location)
            ),
            path=path,
            expected=request.max_count if over_limit else None,
            actual={"requested": kept_rows, "limit": request.max_count} if kept_rows is not None else None,
        )
        return BoundedExecutionEvidence(
            status=BoundedExecutionStatus.FAILED,
            captured=CapturedProducts((), request.max_count),
            diagnostics=(diagnostic, *_warning_diagnostics(message.engine_warnings)),
            files=_reply_file_digests(message.read_files, request, workspace),
        )
    captured = _reply_products(message, request.max_count)
    diagnostics = _reply_smoke_diagnostics(message)
    # A product that asked for 0 rows ran and holds none, which an exact_count 0 expectation proves. A product
    # that asked for more rows and got none did not run.
    base_run_ok = any(
        product.rows or (product.capture is not None and product.capture.requested == 0 and product.capture.complete)
        for product in captured.products
    )
    # A side-effect run of a clear or drop succeeded when the engine raised nothing; it captures no rows.
    ran_operation = bool(message.executed_operations)
    # A skipped clear or drop is reported, not failed: bounded execution neither ran it nor proves its effect.
    skipped: tuple[Diagnostic, ...] = ()
    for name in message.skipped_operations:
        skipped += (
            Diagnostic(
                code=AuthoringSystemDiagnosticCode.NOT_EXECUTED,
                phase=DiagnosticPhase.EVIDENCE,
                severity="warning",
                message=(
                    f"'{name}' is a destructive database operation (clear or drop); bounded execution did not "
                    "run it, so its effect is not proved."
                ),
                remediation=(
                    "Run it with authoring run --allow-side-effects or datamimic run against the target, and "
                    "check the database state there."
                ),
            ),
        )
    if not base_run_ok and (captured.products or not (skipped or ran_operation)):
        diagnostics += (
            Diagnostic(
                code=AuthoringSystemDiagnosticCode.NOT_EXECUTED,
                phase=DiagnosticPhase.EVIDENCE,
                message="Bounded execution produced no captured rows.",
                remediation="Use a descriptor that produces the required bounded data.",
            ),
        )
    base_run_ok = base_run_ok or ((bool(skipped) or ran_operation) and not captured.products)
    return BoundedExecutionEvidence(
        status=(
            BoundedExecutionStatus.FAILED
            if not base_run_ok
            else BoundedExecutionStatus.SMOKE_FAILED
            if diagnostics
            else BoundedExecutionStatus.PASSED
        ),
        captured=captured,
        # Warnings follow ok: they inform and never reject.
        diagnostics=diagnostics + skipped + _warning_diagnostics(message.engine_warnings),
        smoke_export=message.smoke_export,
        source_accesses=tuple(
            SourceAccessEvidence(source_type=source_type, requests=count)
            for source_type, count in message.source_accesses
        ),
        files=_reply_file_digests(message.read_files, request, workspace),
        planned_operations=tuple(
            PlannedOperation(client=client, entity=entity, ddl=ddl) for client, entity, ddl in message.planned_tables
        ),
    )


def _requires_workspace_snapshot(request: BoundedExecutionRequest, workspace: AuthoringWorkspaceContext) -> bool:
    """Only omit host files when registered DSL facts prove no resource dependency.

    Arbitrary expressions and extensions stay on the bounded full-snapshot path;
    their file dependencies cannot be inferred from XML declarations.
    """
    from datamimic_ce.domains.api import iter_generator_types
    from datamimic_ce.engine.dsl.api import DescriptorParser, get_element_definition, parse_xml_source
    from datamimic_ce.engine.dsl.vocabulary.contracts.dsl_element import BoundedExecutionStrategy

    root = parse_xml_source(request.xml)
    generators = {generator.__name__ for generator in iter_generator_types()}
    requires_snapshot = False
    descriptor_dir = workspace.resolve_descriptor_path().parent

    def check_resource(value: str) -> None:
        relative = Path(value)
        if relative.is_absolute() or "\\" in value:
            raise ValueError("workspace resources must use relative contained paths")
        if not (descriptor_dir / relative).resolve(strict=False).is_relative_to(workspace.root):
            raise ValueError("workspace resource resolves outside the bound root")

    from datamimic_ce.engine.dsl.vocabulary.source_capabilities import source_file_format_for

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        definition = get_element_definition(element.tag)
        if definition is None:
            requires_snapshot = True
            continue
        if definition.client_family:
            requires_snapshot = True
        source = element.attrib.get("source")
        if source is not None and source_file_format_for(element.tag, source, element.attrib.get("type")) is not None:
            check_resource(source)
        export_uri = element.attrib.get("exportUri")
        if export_uri is not None:
            check_resource(export_uri)
        uri = element.attrib.get("uri")
        if uri is not None:
            check_resource(uri)
        if definition.tag == "demographics":
            check_resource(element.attrib.get("directory", "."))
        profile = definition.bounded_execution_profile
        # A library may read workspace files, and inline code names none in its attributes.
        if (
            profile.strategy in (BoundedExecutionStrategy.UNSUPPORTED, BoundedExecutionStrategy.PYTHON_LIBRARY)
            or profile.dependency_attribute
        ):
            requires_snapshot = True
        # These are exact DSL attribute names, not searches in source text.
        if set(element.attrib) & {"source", "uri", "script", "condition", "selector", "converter"}:
            requires_snapshot = True
        generator = element.attrib.get("generator")
        if generator is not None and generator not in generators:
            requires_snapshot = True
        if definition.tag in {"demographics", "generator", "assert", "if", "else-if", "while"}:
            requires_snapshot = True
    if requires_snapshot:
        return True
    # Apply the actual parser as the final proof, with the same contained loader.
    DescriptorParser.parse_xml(
        request.xml,
        workspace.resolve_descriptor_path(),
        dict(request.environment_properties),
        "production",
        profile_loader=workspace.load_connection_profile,
        logical_descriptor_path=request.descriptor_path.as_posix(),
    )
    return False


def _child_environment(environment: Mapping[str, str], hash_seed: int | None) -> dict[str, str] | None:
    """None lets the child inherit this process's environment unchanged."""
    if hash_seed is None and not environment:
        return None
    seeded = {} if hash_seed is None else {"PYTHONHASHSEED": str(hash_seed)}
    return {**os.environ, **environment, **seeded}


class CeBoundedExecutor:
    def __init__(
        self,
        workspace_context: AuthoringWorkspaceContext | None = None,
        environment: Mapping[str, str] | None = None,
    ) -> None:
        self._workspace_context = workspace_context
        # Variables of the project's own .env; only the child sees them, never this process.
        self._environment = dict(environment or {})

    def execute(self, request: BoundedExecutionRequest) -> BoundedExecutionEvidence:
        from datamimic_ce.domains.api import configured_dataset_overrides

        request = BoundedExecutionRequest.model_validate_json(request.model_dump_json())
        if configured_dataset_overrides():
            return _failure(
                AuthoringSystemDiagnosticCode.ENVIRONMENT,
                "Bounded execution does not support configured external Domain dataset roots.",
                request.max_count,
            )
        workspace = self._workspace_context
        if workspace is not None and request.descriptor_path != workspace.descriptor_path:
            return _failure(
                AuthoringSystemDiagnosticCode.DESCRIPTOR,
                "Descriptor path does not match the bound workspace.",
                request.max_count,
            )
        result: BoundedExecutionEvidence
        temporary = tempfile.TemporaryDirectory(prefix="datamimic-bounded-")
        try:
            private_root = Path(temporary.name)
            private_workspace = private_root / "workspace"
            try:
                if workspace is None:
                    private_workspace.mkdir()
                    _requires_workspace_snapshot(
                        request, AuthoringWorkspaceContext(private_workspace, request.descriptor_path)
                    )
                else:
                    if _requires_workspace_snapshot(request, workspace):
                        _snapshot_workspace(workspace.root, private_workspace)
                    else:
                        private_workspace.mkdir()
                request_file = private_root / "request.json"
                request_file.write_text(request.model_dump_json(), encoding="utf-8")
            except (OSError, ValueError, etree.XMLSyntaxError):
                result = _failure(
                    AuthoringSystemDiagnosticCode.ENVIRONMENT,
                    "Bounded workspace could not be copied safely.",
                    request.max_count,
                )
            else:
                result = self._execute_child(
                    request, private_workspace, request_file, private_root / "reply.json", self._environment
                )
        finally:
            try:
                temporary.cleanup()
            except OSError as error:
                result = _failure(
                    AuthoringSystemDiagnosticCode.CLEANUP,
                    "Private bounded workspace could not be removed.",
                    request.max_count,
                    actual={"errno": error.errno, "type": type(error).__name__, "reason": error.strerror},
                    location=DiagnosticLocation(file=Path(error.filename).name) if error.filename else None,
                )
        return result

    @staticmethod
    def _execute_child(
        request: BoundedExecutionRequest,
        workspace: Path,
        request_file: Path,
        reply_file: Path,
        environment: Mapping[str, str],
    ) -> BoundedExecutionEvidence:
        command = [
            sys.executable,
            "-P",
            "-m",
            "datamimic_ce.authoring.adapters.bounded_executor_child",
            str(request_file),
            str(reply_file),
            str(workspace),
        ]
        stderr_file = reply_file.parent / "stderr.log"
        try:
            # A file, not a pipe: the child never blocks on a full pipe and this process buffers nothing.
            stderr_descriptor = os.open(stderr_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
            try:
                process, job = _start_process_tree(
                    subprocess.Popen,
                    command,
                    kill_on_close=True,  # no bounded child may outlive a crashed parent
                    env=_child_environment(environment, request.hash_seed),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_descriptor,
                    start_new_session=os.name == "posix",
                )
            finally:
                os.close(stderr_descriptor)
        except OSError:
            return _failure(
                AuthoringSystemDiagnosticCode.CHILD_CRASH, "Bounded child could not start.", request.max_count
            )
        result: BoundedExecutionEvidence
        deadline = time.monotonic() + request.timeout_seconds
        try:
            while not reply_file.exists():
                if process.poll() is not None:
                    result = _failure(
                        AuthoringSystemDiagnosticCode.CHILD_CRASH,
                        "Bounded child exited without evidence.",
                        request.max_count,
                        actual={"exit_code": process.returncode, "stderr_tail": _stderr_excerpt(stderr_file)},
                    )
                    break
                if time.monotonic() >= deadline:
                    result = _failure(
                        AuthoringSystemDiagnosticCode.TIMEOUT,
                        "Bounded execution exceeded its timeout.",
                        request.max_count,
                    )
                    break
                time.sleep(0.01)
            else:
                try:
                    payload = _read_reply(reply_file, deadline)
                    # Besides a refused reply (a diagnostic), only a file the reply names and the run removed raises
                    # here, as OSError. Any other error is a defect and propagates.
                    result = _decode_reply(payload, request, workspace)
                except OSError:
                    result = _failure(
                        AuthoringSystemDiagnosticCode.SERIALIZATION,
                        "Bounded child evidence could not be read safely.",
                        request.max_count,
                    )
        finally:
            try:
                _terminate_process_tree(process, job)
            except (OSError, subprocess.TimeoutExpired):
                result = _failure(
                    AuthoringSystemDiagnosticCode.CLEANUP,
                    "Bounded process tree could not be terminated and reaped.",
                    request.max_count,
                )
            finally:
                if job is not None:
                    job.close()
        return result
