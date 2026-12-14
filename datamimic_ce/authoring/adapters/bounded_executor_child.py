# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""One private-process CE execution, using the existing engine capture core."""

from __future__ import annotations

import dataclasses
import os
import re
import sqlite3
import sqlite3.dbapi2
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import nullcontext
from enum import Enum
from pathlib import Path
from typing import Protocol, TypeVar, overload

from datamimic_ce.authoring.adapters.dryrun import _run_engine_capture
from datamimic_ce.authoring.adapters.windows_snapshot import posix_os
from datamimic_ce.authoring.adapters.worker_messages import SHOWN_WARNINGS, EngineWarning, UnsupportedErrorState
from datamimic_ce.authoring.adapters.worker_reply import (
    MAX_REPLY_BYTES,
    UnencodableReason,
    encode_worker_reply,
    unencodable_reply,
)
from datamimic_ce.authoring.adapters.workspace import (
    AuthoringWorkspaceContext,
    Host,
    _normalise_windows_target,
    file_target_check,
)
from datamimic_ce.authoring.domain.requests import BoundedExecutionRequest
from datamimic_ce.engine.dsl.parsers.input.resource import resource_reader_scope
from datamimic_ce.engine.io.api import guard_connection, sqlite_uri_path
from datamimic_ce.errors import (
    CollectedWarning,
    DescriptorLocation,
    SourceOutsideProjectError,
    bounded_source_read_scope,
    collect_task_warnings,
    file_target_scope,
    outside_write_error,
)


class _AuditEvent(Enum):
    OPEN = "open"
    BIND = "socket.bind"
    CONNECT = "sqlite3.connect"

    @classmethod
    def decode(cls, name: str) -> _AuditEvent | None:
        try:
            return cls(name)
        except ValueError:
            return None


# Audit events that start a process; refused in every bounded run without side effects.
_PROCESS_EVENTS = frozenset(
    {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.startfile"}
)
# Audit events whose first two arguments name the paths they change, with the argument positions that carry dir_fd
# (-1 or None when absent); () marks events without one. CPython 3.11-3.13 raises no event for os.mkfifo or os.mknod,
# so _contain replaces both.
_PATH_EVENTS: dict[str, tuple[int, ...]] = {
    "os.remove": (1,),
    "os.rmdir": (1,),
    "shutil.rmtree": (1,),
    "os.mkdir": (2,),
    "os.chmod": (2,),
    "os.symlink": (2,),
    "os.rename": (2, 3),
    "os.link": (2, 3),
    "os.utime": (3,),
    "os.chown": (3,),
    "os.truncate": (),
    "os.chflags": (),
    "os.setxattr": (),
    "os.removexattr": (),
    "shutil.copyfile": (),
    "shutil.copytree": (),
    "shutil.move": (),
}
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
_SQLITE_TARGET = re.compile(r":memory:|(?P<filename>[^\0]+)")


_FsPath = str | bytes | os.PathLike[str] | os.PathLike[bytes]


def _abstract_socket(address: str | bytes) -> bool:
    # Linux abstract addresses have a NUL before the name. An empty address is not abstract.
    prefix, separator, _ = os.fsdecode(address).partition("\0")
    return bool(separator) and not prefix


def _resolved(path: _FsPath, *, fold_case: bool = True) -> str:
    """Resolve paths for containment and preserve spelling when recording a checked read."""
    name = os.fsdecode(path)
    if os.name == Host.WINDOWS and _normalise_windows_target(name) is None:
        # Device paths cannot compare equal to workspace paths. Keep their spelling for the null exception.
        resolved = name
    else:
        resolved = os.path.realpath(name)
        if os.name == Host.WINDOWS:
            resolved = _normalise_windows_target(resolved) or resolved
    return os.path.normcase(resolved) if fold_case else resolved


def _writing_open(mode: object, flags: object) -> bool:
    """Whether an ``open`` audit event asks for a writable handle."""
    return (isinstance(mode, str) and any(char in mode for char in "wax+")) or (
        isinstance(flags, int) and bool(flags & _WRITE_FLAGS)
    )


# os.mkfifo and os.mknod raise no audit event; in the contained child they are replaced by these refusals.
def _refuse_mkfifo(path: _FsPath, mode: int = 0o666, *, dir_fd: int | None = None) -> None:
    raise PermissionError("Bounded execution may write only new files inside its private workspace")


def _refuse_mknod(path: _FsPath, mode: int = 0o600, device: int = 0, *, dir_fd: int | None = None) -> None:
    raise PermissionError("Bounded execution may write only new files inside its private workspace")


def _contain(private_root: Path, workspace: Path, transport: tuple[Path, ...]) -> tuple[set[str], set[str]]:
    """Refuse writes outside ``private_root``, writes to files the workspace snapshot already holds, and new
    processes for the rest of this child process. Snapshot files are what the run was checked against: a
    library must not replace a later, already-checked library (#360) or a resource the proof reads. The
    ``transport`` files stay refused while the returned set holds them; the child clears it to write its reply,
    so the run cannot forge that reply. The second returned set collects the snapshot files the run opens for
    reading, as workspace-relative POSIX paths: the files its proof depends on.

    The engine itself writes only below the temp directory, which moves into ``private_root``. An audit
    hook cannot be removed once installed; native code outside the audited calls is not covered. The refusal
    is a plain PermissionError: the reply carries it as a registered native cause.
    """
    allowed = _resolved(private_root)
    # Directories too: renaming one away and back would otherwise rewrite its files unseen.
    snapshot = frozenset(
        _resolved(os.path.join(directory, name))
        for directory, directories, names in os.walk(workspace)
        for name in (*directories, *names, "")
    )
    workspace_root = _resolved(workspace, fold_case=False)
    files = frozenset(
        _resolved(os.path.join(directory, name)) for directory, _, names in os.walk(workspace) for name in names
    )
    read: set[str] = set()
    reply = {_resolved(path) for path in transport}
    # Windows resolves "nul" to "\\.\nul", so both spellings name the null device.
    null_device = {os.path.normcase(os.devnull), _resolved(os.devnull)}
    temporary = private_root / "tmp"
    os.makedirs(temporary, exist_ok=True)
    # Python's tempfile is the engine's only temp writer; processes are refused and C code is not audited.
    tempfile.tempdir = str(temporary)

    def contained(path: str | bytes | os.PathLike[str]) -> bool:
        target = _resolved(path)
        return target[: len(allowed) + 1] == allowed + os.sep and target not in snapshot and target not in reply

    def hook(event: str, args: tuple[object, ...]) -> None:
        if event in _PROCESS_EVENTS:
            raise PermissionError("Bounded execution cannot start a process")
        kind = _AuditEvent.decode(event)
        if kind is _AuditEvent.OPEN:
            path, mode, flags = args
            writing = _writing_open(mode, flags)
            # An integer path is a file descriptor, opened and checked before. os.open (mode None) reports no
            # dir_fd, so a relative os.open write may land anywhere; the engine opens absolute paths only.
            # Writing to the null device is the one write outside the root the engine needs; only open gets it.
            if (
                writing
                and isinstance(path, (str, bytes, os.PathLike))
                and _resolved(path) not in null_device
                and (not contained(path) or (mode is None and not os.path.isabs(os.fsdecode(path))))
            ):
                raise PermissionError("Bounded execution may write only new files inside its private workspace")
            if not writing and isinstance(path, (str, bytes, os.PathLike)):
                real = _resolved(path, fold_case=False)
                if os.path.normcase(real) in files:
                    read.add(Path(os.path.relpath(real, workspace_root)).as_posix())
        elif event in _PATH_EVENTS:
            # Limit: shutil.rmtree of a non-empty relative tree stays refused; its inner events carry a real fd,
            # which looks like a caller's dir_fd.
            carries_dir_fd = any(isinstance(value := args[i], int) and value >= 0 for i in _PATH_EVENTS[event])
            # A file-descriptor form (os.chmod(fd), os.utime(fd)) names no path to check, so it is refused.
            if isinstance(args[0], int):
                raise PermissionError("Bounded execution may write only new files inside its private workspace")
            for path in args[:2]:
                # A relative path beside a real dir_fd resolves against a directory the event does not name.
                if isinstance(path, (str, bytes, os.PathLike)) and (
                    not contained(path) or (carries_dir_fd and not os.path.isabs(os.fsdecode(path)))
                ):
                    raise PermissionError("Bounded execution may write only new files inside its private workspace")
        elif kind is _AuditEvent.BIND:
            address = args[1]
            # Every non-tuple address is an AF_UNIX path. CPython also takes any buffer there; it cannot be read as a
            # path here, so it is refused like every other path outside the root.
            if not isinstance(address, tuple) and (
                not isinstance(address, (str, bytes))
                # A leading NUL names a Linux abstract socket, which creates no inode (not tested on Linux).
                or (not _abstract_socket(address) and not contained(address))
            ):
                raise PermissionError("Bounded execution may write only new files inside its private workspace")

    sys.addaudithook(hook)
    if posix_os is not None and os.name == Host.POSIX:
        posix_os.mkfifo = _refuse_mkfifo
        posix_os.mknod = _refuse_mknod
    return reply, read


_ConnectionT = TypeVar("_ConnectionT", bound=sqlite3.Connection)


class _SQLiteModule(Protocol):
    Connection: type[sqlite3.Connection]


def _contain_side_effect_writes(private_root: Path, *, workspace: Path | None = None) -> None:
    """#869: confine file writes to the private copy even when side effects are allowed.

    This is deliberately narrower than `_contain`: it refuses only outside file opens for writing and outside path
    mutations. It leaves process starts, socket connects and every other operation a declared database, MongoDB or
    Kafka-like client needs alone. The resolved check is the same one `_contain` uses, so a symbolic link cannot
    point a write outside the copy. The refusal is a registered user error with I605; the runtime
    locates it at the statement that made the write and reports only the file name, because the written path may
    name a host path.
    """
    check_write = file_target_check(private_root, Path.cwd())
    check_database = file_target_check(workspace or private_root, Path.cwd())
    location = DescriptorLocation("execute", attribute="script")

    def inside(path: _FsPath, *, database: bool = False) -> bool:
        try:
            name = os.fsdecode(path)
            (check_database if database else check_write)(Path(os.path.abspath(name)), location, name)
        except (SourceOutsideProjectError, OSError, ValueError):
            return False
        return True

    # Writing to the null device creates no file; keep the one exception of the full containment mode.
    null_device = {os.path.normcase(os.devnull), _resolved(os.devnull)}
    # tempfile is a library's usual scratch writer; give it a private directory rather than refusing an incidental
    # write to the host temp directory. This is the same redirection the full containment mode uses.
    temporary = private_root / "tmp"
    os.makedirs(temporary, exist_ok=True)
    tempfile.tempdir = str(temporary)

    def refuse(path: _FsPath) -> None:
        raise outside_write_error(path)

    def hook(event: str, args: tuple[object, ...]) -> None:
        kind = _AuditEvent.decode(event)
        if kind is _AuditEvent.OPEN:
            path, mode, flags = args
            if (
                _writing_open(mode, flags)
                and isinstance(path, (str, bytes, os.PathLike))
                and _resolved(path) not in null_device
                # os.open reports no dir_fd in the audit event. A relative target could therefore resolve against
                # a descriptor outside the private copy; refuse it as the full containment mode already does.
                and (not inside(path) or (mode is None and not os.path.isabs(os.fsdecode(path))))
            ):
                refuse(path)
        elif event in _PATH_EVENTS:
            carries_dir_fd = any(isinstance(fd := args[index], int) and fd >= 0 for index in _PATH_EVENTS[event])
            paths = tuple(value for value in args[:2] if isinstance(value, (str, bytes, os.PathLike)))
            if isinstance(args[0], int) and not paths:
                # A file-descriptor form names no path; the caller is told what failed without a host path.
                refuse("(file descriptor)")
            for path in paths:
                # A relative path beside a real dir_fd resolves against a directory the event does not name.
                if not inside(path) or (carries_dir_fd and not os.path.isabs(os.fsdecode(path))):
                    refuse(path)
        elif kind is _AuditEvent.BIND:
            address = args[1]
            if isinstance(address, tuple):
                return  # Network address, not a file.
            if not isinstance(address, (str, bytes)):
                refuse("(socket path)")
            elif not _abstract_socket(address) and not inside(address):
                # Abstract UNIX sockets have no filesystem entry.
                refuse(address)
        elif kind is _AuditEvent.CONNECT:
            database = args[0]
            if not isinstance(database, (str, bytes, os.PathLike)):
                refuse("(SQLite database)")
                return
            name = os.fsdecode(database)
            uri = name.startswith("file:")
            target = sqlite_uri_path(name) if uri else name
            parsed = _SQLITE_TARGET.fullmatch(target)
            memory = parsed is not None and parsed["filename"] is None
            if memory and not uri:
                return
            # The event does not say whether uri=True, so check both the literal filename and URI path.
            if (os.name != Host.WINDOWS and not inside(name, database=True)) or (
                not memory and (parsed is None or not inside(target, database=True))
            ):
                refuse(target or "(temporary SQLite database)")

    sys.addaudithook(hook)

    # Forward the running Python version's SQLite arguments, including custom factories.
    original_connect: Callable[..., sqlite3.Connection] = sqlite3.connect

    def check_attachment(name: str) -> None:
        check_database(Path.cwd() / name, location, name)

    class GuardedConnection(sqlite3.Connection):
        def __init__(self, *args: object, **kwargs: object) -> None:
            initialize: Callable[..., None] = super().__init__
            initialize(*args, **kwargs)
            guard_connection(self, check_attachment)

    # Preserve the return type of both positional and keyword factories.
    @overload
    def guarded_connect(
        database: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        timeout: float = ...,
        detect_types: int = ...,
        isolation_level: str | None = ...,
        check_same_thread: bool = ...,
        cached_statements: int = ...,
        uri: bool = ...,
        *,
        autocommit: bool = ...,
    ) -> sqlite3.Connection: ...

    @overload
    def guarded_connect(
        database: object,
        timeout: object,
        detect_types: object,
        isolation_level: object,
        check_same_thread: object,
        factory: type[_ConnectionT],
        *args: object,
        **kwargs: object,
    ) -> _ConnectionT: ...

    @overload
    def guarded_connect(*args: object, factory: type[_ConnectionT], **kwargs: object) -> _ConnectionT: ...

    def guarded_connect(*args: object, **kwargs: object) -> sqlite3.Connection:
        if len(args) <= 5:
            kwargs.setdefault("factory", GuardedConnection)
        connection = original_connect(*args, **kwargs)
        guard_connection(connection, check_attachment)
        return connection

    # sqlite3 re-exports these names, so both module namespaces need the same guards.
    def install(module: _SQLiteModule) -> None:
        module.Connection = GuardedConnection

    install(sqlite3)
    install(sqlite3.dbapi2)
    sqlite3.connect = sqlite3.dbapi2.connect = guarded_connect
    if posix_os is not None and os.name == Host.POSIX:
        original_mkfifo = posix_os.mkfifo
        original_mknod = posix_os.mknod

        def guarded_mkfifo(path: _FsPath, mode: int = 0o666, *, dir_fd: int | None = None) -> None:
            # A relative name with a directory descriptor resolves against that descriptor, not the child's cwd.
            if not inside(path) or (dir_fd is not None and not os.path.isabs(os.fsdecode(path))):
                refuse(path)
            original_mkfifo(path, mode, dir_fd=dir_fd)

        def guarded_mknod(path: _FsPath, mode: int = 0o600, device: int = 0, *, dir_fd: int | None = None) -> None:
            if not inside(path) or (dir_fd is not None and not os.path.isabs(os.fsdecode(path))):
                refuse(path)
            original_mknod(path, mode, device, dir_fd=dir_fd)

        posix_os.mkfifo = guarded_mkfifo
        posix_os.mknod = guarded_mknod


def main() -> None:
    # A fresh environment imports modules for the first time inside the child. Bytecode caches are implementation
    # scratch, not run output, and must not be attempted outside the private copy either containment mode allows.
    sys.dont_write_bytecode = True
    request_file, reply_file, root = map(Path, sys.argv[1:])
    request = BoundedExecutionRequest.model_validate_json(request_file.read_text(encoding="utf-8"))
    descriptor = request.descriptor_path
    workspace = AuthoringWorkspaceContext(root, descriptor)
    path = workspace.resolve_descriptor_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="" keeps the bytes the parent hashed; Windows would otherwise rewrite line endings.
    path.write_text(request.xml, encoding="utf-8", newline="")
    os.chdir(root)
    staging = Path(f"{reply_file}.tmp")
    guarded: set[str]
    read: set[str]
    if request.allow_side_effects:
        _contain_side_effect_writes(reply_file.parent, workspace=root)
        guarded, read = set(), set()
    else:
        guarded, read = _contain(reply_file.parent, root, (request_file, reply_file, staging))

    def read_resource(resource: Path) -> bytes:
        # The contained reader opens by dir_fd, which the open audit event does not report; record it here.
        data = workspace.read_resource_bytes(resource)
        read.add(Path(os.path.abspath(resource)).relative_to(workspace.root).as_posix())
        return data

    try:
        with (
            file_target_scope(file_target_check(workspace.root, path.parent))
            if request.allow_side_effects
            else nullcontext(),
            resource_reader_scope(read_resource),
            bounded_source_read_scope(),
            collect_task_warnings() as found,
        ):
            message = _run_engine_capture(
                path,
                request.max_count,
                request.allow_side_effects,
                request.smoke_export,
                profile_loader=workspace.load_connection_profile,
                environment_properties=dict(request.environment_properties),
                logical_descriptor_path=request.descriptor_path.as_posix(),
                workspace_root=workspace.root,
            )
    except UnsupportedErrorState:
        # The run raised a user error without registered facts; the parent refuses this reply like any other.
        payload = unencodable_reply(UnencodableReason.ERROR)
    else:
        shown = (_engine_warning(item) for item in found if item.code in SHOWN_WARNINGS)
        engine_warnings = tuple(dict.fromkeys(shown))
        message = dataclasses.replace(message, read_files=tuple(sorted(read)), engine_warnings=engine_warnings)
        payload = encode_worker_reply(message)
    if len(payload) > MAX_REPLY_BYTES:
        raise ValueError("bounded child evidence exceeds the transport limit")
    guarded.clear()
    staging.write_bytes(payload)
    staging.replace(reply_file)
    # Keep the tree leader alive until the parent stops the process group or Windows job object.
    time.sleep(request.timeout_seconds + 5)


def _engine_warning(item: CollectedWarning) -> EngineWarning:
    return EngineWarning(item.code, (item.script, item.line) if item.script is not None and item.line else None)


if __name__ == "__main__":
    main()
