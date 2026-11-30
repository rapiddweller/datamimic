# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Private workspace and process ownership for one bounded CE execution."""

from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from contextlib import nullcontext, suppress
from hashlib import sha256
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Literal

from lxml import etree
from pydantic import JsonValue, ValidationError

import datamimic_ce.authoring.adapters.dryrun as dryrun
from datamimic_ce.authoring.adapters.windows_job import (
    SupervisedJob,
    close_supervised,
    start_supervised,
    terminate_and_reap,
)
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
from datamimic_ce.errors import (
    DescriptorLocation,
    GeneratorConfigError,
    IssueCode,
    SourceOutsideProjectError,
    TaskConfigError,
    outside_target_project_error,
    source_outside_project_error,
    source_outside_reason,
)
from datamimic_ce.errors.catalog import get_issue_definition

_MAX_WORKSPACE_BYTES = 256 * 1024 * 1024
_MAX_WORKSPACE_FILE_BYTES = MAX_RESOURCE_BYTES
_MAX_WORKSPACE_FILES = 2_000
_MAX_WORKSPACE_ENTRIES = 4_000
_MAX_WORKSPACE_DEPTH = 64
# A sharing violation on the just-renamed reply is brief; a real permission problem must surface promptly.
_REPLY_SHARE_RETRY_SECONDS = 0.5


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


def _source_refusal(error: SourceOutsideProjectError, request: BoundedExecutionRequest) -> BoundedExecutionEvidence:
    """The parent's own preflight refusal: the located reason replaces the generic workspace-copy error."""
    location = error.location
    entry = request.descriptor_path.as_posix()
    path: tuple[str, ...] = ("descriptor", entry)
    if location is not None:
        if location.descriptor_path is not None and location.descriptor_path != entry:
            path = ("include", location.descriptor_path)
        path += (location.element_tag,)
        if location.attribute is not None:
            path += (location.attribute,)
    diagnostic = Diagnostic(
        code=error.issue_code or IssueCode.PARSER_VALIDATION_FAILED,
        phase=DiagnosticPhase.EVIDENCE,
        message=error.build_reason or str(error),
        remediation=error.build_remediation or "Write the source as a project-relative path.",
        location=diagnostic_location(location),
        path=path,
    )
    return BoundedExecutionEvidence(
        status=BoundedExecutionStatus.FAILED,
        captured=CapturedProducts((), request.max_count),
        diagnostics=(diagnostic,),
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


def _start_process_tree(
    popen: Callable[..., subprocess.Popen[bytes]], command: list[str], *, kill_on_close: bool, **options: object
) -> tuple[subprocess.Popen[bytes], SupervisedJob | None]:
    """Start the child through the platform adapter; Windows holds it in a job from its first instruction."""
    return start_supervised(popen, command, kill_on_close=kill_on_close, **options)


def _close_process_tree(job: SupervisedJob | None) -> None:
    """Release the supervisor handle through the adapter; a normal run keeps its background children."""
    close_supervised(job)


def _terminate_process_tree(process: subprocess.Popen[bytes], job: SupervisedJob | None) -> None:
    """Stop every process of the child's tree and prove that none survives.

    POSIX kills the private process group. Windows terminates the job the child ran in from its start and
    then requires the job to count no live process: taskkill's exit code and a parent-link walk both missed
    a worker whose launcher had already exited. The job's members are listed, terminated and waited on by the
    Windows adapter (#765).

    The job's count drops before a killed process has closed its handles, so cleanup also waits on the handle of
    each member. A process that starts after one listing and has fully exited before the next is still stopped
    and counted, but its handle is not waited on. That residual window can include up to the 1 s leader wait
    plus the 10 ms sleep between stop rounds; a fully exited process holds no file handles, so it cannot
    hide an open file.
    """
    if os.name == "nt":
        if job is None:
            raise OSError("no job object holds the bounded process tree")
        terminate_and_reap(job, process=process)
        return
    # macOS gives EPERM when no member of the group is alive but one is not reaped; a live member makes it succeed.
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGTERM)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=0.2)
    with suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired as error:
        raise OSError("bounded process tree could not be reaped") from error


def _read_reply(reply_file: Path, deadline: float) -> bytes:
    """Read the child's reply within the transport limit.

    On Windows another process, typically a virus scanner, can hold the reply open for a moment after the child
    renamed it into place; opening it then fails with a sharing violation. Such a read is retried with backoff for
    a short window, never past the caller's deadline. A persistent permission error then surfaces with its real
    exception instead of spinning for the whole request timeout.

    The native code is deliberately not inspected: winerror 32 (ERROR_SHARING_VIOLATION) and winerror 5
    (ERROR_ACCESS_DENIED) both reach here as PermissionError and end in the same serialization diagnostic.
    Telling them apart would only shorten a persistent denial's bounded 0.5 s wait; it would not change what
    the caller sees.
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
    entry_dir = workspace.resolve_descriptor_path().parent
    entry_name = request.descriptor_path.as_posix()
    visited = {entry_name}

    def check_resource(
        value: str,
        element_tag: str,
        line: int | None,
        attribute: str,
        *,
        base_dir: Path,
        descriptor_name: str,
        include_chain: tuple[str, ...],
    ) -> None:
        # Refusal is a resolved-containment decision, with links followed. The lexical predicate only names the
        # reason for a value containment refuses; a parent part that resolves back inside stays readable. Host-path
        # syntax is refused on every host because POSIX would otherwise name a literal file inside the workspace.
        reason = source_outside_reason(value) if attribute == "source" else None
        relative = Path(value)
        host_syntax = relative.is_absolute() or "\\" in value
        resolved_outside = not (base_dir / relative).resolve(strict=False).is_relative_to(workspace.root)
        refused = host_syntax or resolved_outside
        if attribute == "source" and refused and reason is not None:
            raise source_outside_project_error(
                value,
                element_tag,
                line=line,
                descriptor_path=descriptor_name,
                include_chain=include_chain,
            )
        if refused and attribute == "exportUri":
            # #869: exportUri is the DSL's declared file-write target. Refuse it before the copy with the same
            # located I605 used for outside sources, carrying only the file name. `uri`, `directory` and other
            # resource attributes are read-only; they keep their existing library/source refusal below.
            raise outside_target_project_error(
                value,
                element_tag,
                line=line,
                attribute=attribute,
                descriptor_path=descriptor_name,
                include_chain=include_chain,
            )
        if refused:
            if host_syntax:
                raise ValueError("workspace resources must use relative contained paths")
            raise ValueError("workspace resource resolves outside the bound root")

    from datamimic_ce.engine.dsl.vocabulary.source_capabilities import source_file_format_for

    def validate(
        tree: etree._Element,
        *,
        base_dir: Path,
        descriptor_name: str,
        include_chain: tuple[str, ...],
        depth: int,
        targets_only: bool = False,
    ) -> None:
        nonlocal requires_snapshot
        for element in tree.iter():
            if not isinstance(element.tag, str):
                continue
            definition = get_element_definition(element.tag)
            if definition is None:
                if not targets_only:
                    requires_snapshot = True
                continue
            uri = element.attrib.get("uri")
            export_uri = element.attrib.get("exportUri")
            if export_uri is not None:
                check_resource(
                    export_uri,
                    element.tag,
                    element.sourceline,
                    "exportUri",
                    base_dir=base_dir,
                    descriptor_name=descriptor_name,
                    include_chain=include_chain,
                )
            if targets_only:
                # A step's read resources keep their own library/source diagnostics; only its declared file target
                # is preflighted. The runtime still needs the audit backstop for writes no attribute names.
                if definition.tag != "include":
                    continue
            else:
                if definition.client_family:
                    requires_snapshot = True
                source = element.attrib.get("source")
                if (
                    source is not None
                    and source_file_format_for(element.tag, source, element.attrib.get("type")) is not None
                ):
                    check_resource(
                        source,
                        element.tag,
                        element.sourceline,
                        "source",
                        base_dir=base_dir,
                        descriptor_name=descriptor_name,
                        include_chain=include_chain,
                    )
                if uri is not None:
                    check_resource(
                        uri,
                        element.tag,
                        element.sourceline,
                        "uri",
                        base_dir=base_dir,
                        descriptor_name=descriptor_name,
                        include_chain=include_chain,
                    )
                if definition.tag == "demographics":
                    check_resource(
                        element.attrib.get("directory", "."),
                        element.tag,
                        element.sourceline,
                        "directory",
                        base_dir=base_dir,
                        descriptor_name=descriptor_name,
                        include_chain=include_chain,
                    )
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
            # #869: check included steps too, so a declared target in a step carries its own file, line and include
            # chain. Read resources there are left to the parser and dry run.
            if definition.tag == "include" and uri is not None and depth < 16:
                resolved = (base_dir / uri).resolve(strict=False)
                child = (
                    resolved.relative_to(workspace.root).as_posix() if resolved.is_relative_to(workspace.root) else ""
                )
                if child and child not in visited:
                    visited.add(child)
                    try:
                        text = workspace.read_project_file(PurePosixPath(child)).decode("utf-8")
                    except (FileNotFoundError, OSError):
                        continue  # the parser reports a missing step after the copy
                    try:
                        child_tree = parse_xml_source(text)
                    except Exception:
                        if not targets_only:
                            requires_snapshot = True
                        continue
                    validate(
                        child_tree,
                        base_dir=resolved.parent,
                        descriptor_name=child,
                        include_chain=(*include_chain, descriptor_name),
                        depth=depth + 1,
                        targets_only=True,
                    )

    validate(root, base_dir=entry_dir, descriptor_name=entry_name, include_chain=(), depth=0)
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


def _bounded_runtime_environment(environment: Mapping[str, str]) -> Literal["development", "production"] | None:
    """The runtime environment the child will see, including executor overrides; None makes the child fail."""
    value = environment.get("RUNTIME_ENVIRONMENT", "production")
    if value == "development":
        return "development"
    if value == "production":
        return "production"
    return None


def _declared_sqlite_databases(
    request: BoundedExecutionRequest,
    workspace: AuthoringWorkspaceContext,
    runtime_environment: Literal["development", "production"],
) -> tuple[str, ...]:
    """Effective SQLite database names declared by the entry descriptor and its included steps (#869)."""
    from datamimic_ce.engine.dsl.api import (
        get_element_definition,
        parse_xml_source,
        resource_reader_active,
        resource_reader_scope,
    )
    from datamimic_ce.engine.dsl.parsers.input.properties import parse_properties
    from datamimic_ce.engine.dsl.parsers.setup.database_parser import DatabaseParser
    from datamimic_ce.engine.dsl.parsers.setup.include_parser import IncludeParser
    from datamimic_ce.engine.dsl.vocabulary.enums.dbms_enums import Dbms

    entry_path = workspace.resolve_descriptor_path()
    entry_dir = entry_path.parent
    found: list[str] = []
    entry_child = entry_path.relative_to(workspace.root).as_posix() if entry_path.is_relative_to(workspace.root) else ""

    def walk(
        tree: etree._Element,
        *,
        descriptor_dir: Path,
        properties: dict[str, object],
        active_xml: frozenset[str],
        depth: int,
    ) -> None:
        # The parser mutates the properties it merges with a connection profile; keep each sibling's scope separate.
        scoped = dict(properties)
        for element in tree.iter():
            if not isinstance(element.tag, str):
                continue
            definition = get_element_definition(element.tag)
            if definition is not None and definition.tag == "database":
                try:
                    parser = DatabaseParser(element, dict(scoped))
                    parser.set_runtime_environment(runtime_environment)
                    statement = parser.parse(descriptor_dir, profile_loader=workspace.load_connection_profile)
                except Exception:
                    # The child reports the real descriptor or profile error; this allowlist must fail closed.
                    pass
                else:
                    database = statement.model.database
                    if statement.model.dbms is Dbms.SQLITE and database is not None:
                        found.append(database)
            if definition is None or definition.tag != "include" or depth >= 16:
                continue
            try:
                uri = IncludeParser(element, dict(scoped)).parse().uri
            except Exception:
                # Leave malformed or unresolved includes to the child, without widening the allowlist.
                continue
            if "{" in uri:
                continue
            # Included XML resolves against the entry, as IncludeTask does. Parse-time properties and connection
            # profiles resolve against the descriptor that declares them, as the parsers do.
            suffix = PurePosixPath(uri).suffix
            base_dir = descriptor_dir if suffix == ".properties" else entry_dir
            resolved = (base_dir / uri).resolve(strict=False)
            if not resolved.is_relative_to(workspace.root):
                continue
            child = resolved.relative_to(workspace.root).as_posix()
            if not child:
                continue
            if suffix == ".properties":
                # The parser loads every include into its own descriptor scope; a shared file must therefore be
                # applied on each visit, not deduplicated across sibling steps.
                # Match the child's fresh reads; the process-wide property cache must not freeze an earlier run.
                with (
                    suppress(Exception),
                    nullcontext() if resource_reader_active() else resource_reader_scope(workspace.read_resource_bytes),
                ):
                    scoped.update(parse_properties(resolved))
                continue
            if suffix != ".xml" or child in active_xml:
                continue
            try:
                text = workspace.read_project_file(PurePosixPath(child)).decode("utf-8")
                child_tree = parse_xml_source(text)
            except Exception:
                continue
            walk(
                child_tree,
                descriptor_dir=resolved.parent,
                properties=scoped,
                active_xml=active_xml | {child},
                depth=depth + 1,
            )

    walk(
        parse_xml_source(request.xml),
        descriptor_dir=entry_dir,
        properties=dict(request.environment_properties),
        active_xml=frozenset({entry_child}) if entry_child else frozenset(),
        depth=0,
    )
    return tuple(dict.fromkeys(found))


def _effective_child_environment(environment: Mapping[str, str], hash_seed: int | None) -> dict[str, str]:
    """The exact environment the child sees, including values inherited from this process."""
    seeded = {} if hash_seed is None else {"PYTHONHASHSEED": str(hash_seed)}
    return {**os.environ, **environment, **seeded}


def _child_environment(environment: Mapping[str, str], hash_seed: int | None) -> dict[str, str] | None:
    """None lets the child inherit this process's environment unchanged."""
    if hash_seed is None and not environment:
        return None
    return _effective_child_environment(environment, hash_seed)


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
                effective_workspace: AuthoringWorkspaceContext
                if workspace is None:
                    private_workspace.mkdir()
                    effective_workspace = AuthoringWorkspaceContext(private_workspace, request.descriptor_path)
                    _requires_workspace_snapshot(request, effective_workspace)
                else:
                    effective_workspace = workspace
                    if _requires_workspace_snapshot(request, workspace):
                        _snapshot_workspace(workspace.root, private_workspace)
                    else:
                        private_workspace.mkdir()
                if request.allow_side_effects:
                    # The child hook needs the declared SQLite names to permit only their parent creation.
                    # Popen inherits os.environ when _child_environment returns None; the allowlist must see the
                    # same inherited RUNTIME_ENVIRONMENT the child uses to resolve its connection profile (#869).
                    child_environment = _effective_child_environment(self._environment, request.hash_seed)
                    runtime_environment = _bounded_runtime_environment(child_environment)
                    sqlite_databases = (
                        ()
                        if runtime_environment is None
                        else _declared_sqlite_databases(request, effective_workspace, runtime_environment)
                    )
                    request = request.model_copy(update={"sqlite_databases": sqlite_databases})
                request_file = private_root / "request.json"
                request_file.write_text(request.model_dump_json(), encoding="utf-8")
            except SourceOutsideProjectError as error:
                result = _source_refusal(error, request)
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
                _close_process_tree(job)
        return result
