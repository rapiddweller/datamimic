# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Contain descriptor reads and writes in the caller-owned workspace."""

import ntpath
import os
import re
import secrets
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from datamimic_ce.authoring.adapters.windows_snapshot import EXTENDED_UNC, WindowsSnapshotRoot, binary_flag
from datamimic_ce.authoring.domain.common import validate_workspace_descriptor_path
from datamimic_ce.authoring.domain.project_scaffold import ProjectScaffold
from datamimic_ce.authoring.domain.requests import validate_editable_project_path
from datamimic_ce.authoring.ports import ProjectReader
from datamimic_ce.errors import DescriptorLocation, outside_write_error, source_outside_workspace_error

MAX_RESOURCE_BYTES = 100 * 1024 * 1024


class Host(StrEnum):
    POSIX = "posix"
    WINDOWS = "nt"


def _same_file(before: os.stat_result, after: os.stat_result) -> bool:
    return (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    )


def _read_resource_file(
    path: Path,
    before: os.stat_result,
    *,
    max_bytes: int,
    directory_fd: int | None = None,
    windows_root: WindowsSnapshotRoot | None = None,
) -> bytes:
    if not stat.S_ISREG(before.st_mode) or before.st_size > max_bytes:
        raise ValueError("workspace resource is not a bounded regular file")
    flags = os.O_RDONLY
    if os.name == Host.POSIX:
        flags |= os.O_NOFOLLOW | os.O_NONBLOCK
    else:
        flags |= binary_flag
    name = path.name if directory_fd is not None else path
    descriptor = os.open(name, flags, dir_fd=directory_fd)
    with os.fdopen(descriptor, "rb") as handle:
        if windows_root is not None:
            windows_root.validate_file(handle.fileno(), path)
        opened = os.fstat(handle.fileno())
        if not stat.S_ISREG(opened.st_mode) or not _same_file(before, opened):
            raise ValueError("workspace resource changed before opening")
        data = handle.read(before.st_size + 1)
        if windows_root is not None:
            windows_root.validate_file(handle.fileno(), path)
        after = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        if (
            len(data) != before.st_size
            or not _same_file(before, os.fstat(handle.fileno()))
            or not _same_file(before, after)
        ):
            raise ValueError("workspace resource changed while reading")
        return data


def _is_link(path: Path) -> bool:
    return path.is_symlink()


def _exists(path: Path) -> bool:
    return path.exists()


def _is_dir(path: Path) -> bool:
    return path.is_dir()


def _is_file(path: Path) -> bool:
    return path.is_file()


def _inside(path: Path, root: Path) -> bool:
    resolved: Path = path.resolve(strict=False)
    return resolved == root or root in resolved.parents


def _relative(path: Path, root: Path) -> str:
    relative: Path = path.relative_to(root)
    return relative.as_posix()


def _make_directory(path: Path) -> None:
    path.mkdir(exist_ok=True)


def _write_file(path: Path, content: str, *, overwrite: bool) -> bool:
    """Return whether this write replaced an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        stream = path.open("x", encoding="utf-8")
    except FileExistsError:
        if not overwrite or _is_link(path) or not _is_file(path):
            raise
        with path.open("w", encoding="utf-8") as existing:
            existing.write(content)
        return True
    with stream:
        stream.write(content)
    return False


def check_project_scaffold(
    root: Path, scaffold: ProjectScaffold, *, overwrite: bool = False
) -> tuple[tuple[str, Path], ...]:
    """Refuse, before anything is written, every target that cannot be written safely.

    Every refusal is a one-line `ValueError` or `FileExistsError`; the root need not exist yet.
    """
    if _is_link(root):
        raise ValueError("PROJECT is a symlink; give the real directory")
    if _exists(root) and not _is_dir(root):
        raise ValueError("PROJECT is a file, not a directory")
    resolved_root = root.resolve(strict=False)
    targets = tuple((str(file.path), resolved_root.joinpath(*file.path.parts)) for file in scaffold.files)
    for name, target in targets:
        for step in (target, *target.parents):
            if step == resolved_root:
                break
            if _is_link(step):
                raise ValueError(f"{_relative(step, resolved_root)} is a symlink; nothing written")
            if step is not target and _exists(step) and not _is_dir(step):
                raise ValueError(f"{_relative(step, resolved_root)} is not a directory; nothing written")
        if not _inside(target, resolved_root):
            raise ValueError(f"{name} resolves outside the project directory")
        if _exists(target) and not _is_file(target):
            raise ValueError(f"{name} exists and is not a file; nothing written")
    existing = [name for name, target in targets if _exists(target)]
    if existing and not overwrite:
        raise FileExistsError(", ".join(existing))
    return targets


def write_project_scaffold(
    root: Path, scaffold: ProjectScaffold, *, overwrite: bool = False, directories: tuple[str, ...] = ()
) -> tuple[str, ...]:
    """Write a starter project into a real directory; never follow a symlink, and never overwrite unless asked.

    Return the names of existing files replaced by this operation.
    The empty `directories` are created with the files, and every check runs before the first write.
    """
    targets = check_project_scaffold(root, scaffold, overwrite=overwrite)
    directory_paths = tuple((name, root.joinpath(name)) for name in directories)
    for name, path in directory_paths:
        if _is_link(path):
            raise ValueError(f"{name} is a symlink; nothing written")
        if _exists(path) and not _is_dir(path):
            raise ValueError(f"{name} exists and is not a directory; nothing written")
    root.mkdir(parents=True, exist_ok=True)
    for _, path in directory_paths:
        _make_directory(path)
    written: list[str] = []
    overwritten: list[str] = []
    for file, (_, target) in zip(scaffold.files, targets, strict=True):
        try:
            if _write_file(target, file.content, overwrite=overwrite):
                overwritten.append(str(file.path))
        except OSError as error:
            previous = ", ".join(written) or "none"
            raise OSError(
                f"could not write {file.path} (file may be partial); files already written: {previous}: {error}"
            ) from error
        written.append(str(file.path))
    return tuple(overwritten)


@dataclass(frozen=True)
class WorkspaceReader:
    root: Path
    descriptor_path: PurePosixPath = PurePosixPath("model.xml")

    def __post_init__(self) -> None:
        validate_workspace_descriptor_path(self.descriptor_path)
        resolved_root = self.root.resolve(strict=True)
        if not resolved_root.is_dir():
            raise ValueError("authoring workspace root must be a directory")
        object.__setattr__(self, "root", resolved_root)
        self.resolve_descriptor_path()

    def resolve_descriptor_path(self, descriptor_path: PurePosixPath | None = None) -> Path:
        relative_path = validate_workspace_descriptor_path(descriptor_path or self.descriptor_path)
        resolved_path = self.root.joinpath(*relative_path.parts).resolve(strict=False)
        if not resolved_path.is_relative_to(self.root):
            raise ValueError("descriptor_path resolves outside the authoring workspace")
        return resolved_path

    def read_project_file(self, path: PurePosixPath, *, max_bytes: int | None = None) -> bytes:
        """One project file by its workspace path, through the same contained reader."""
        return self.read_resource_bytes(self.resolve_descriptor_path(path), max_bytes=max_bytes)

    def read_editable_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes:
        """Read the same lexical file that an edit would replace, without following an alias."""
        return self.read_contained_project_file(validate_editable_project_path(path), max_bytes=max_bytes)

    def read_contained_project_file(self, path: PurePosixPath, *, max_bytes: int) -> bytes:
        """Read a bounded workspace file by lexical path without following an alias."""
        relative = validate_workspace_descriptor_path(path)
        return self.read_resource_bytes(self.root.joinpath(*relative.parts), max_bytes=max_bytes)

    def list_project_files(self) -> tuple[PurePosixPath, ...]:
        """Every regular file of the workspace, relative and sorted; a link is neither listed nor followed."""
        found: list[PurePosixPath] = []
        for directory, _, names in os.walk(self.root, followlinks=False):
            folder = Path(directory)
            found.extend(
                PurePosixPath(folder.relative_to(self.root).joinpath(name).as_posix())
                for name in names
                if stat.S_ISREG(os.lstat(folder / name).st_mode)
            )
        return tuple(sorted(found))

    def read_resource_bytes(
        self, path: Path, *, max_bytes: int | None = None, files: ProjectReader | None = None
    ) -> bytes:
        # Resolve lexical parents without following links before opening the rooted walk.
        limit = min(MAX_RESOURCE_BYTES, max_bytes) if max_bytes is not None else MAX_RESOURCE_BYTES
        absolute = Path(os.path.abspath(path))
        try:
            relative = absolute.relative_to(self.root)
        except ValueError as error:
            raise source_outside_workspace_error() from error
        if not relative.parts:
            raise ValueError("workspace root is not a resource file")
        if files is not None:
            return files.read_contained_project_file(PurePosixPath(*relative.parts), max_bytes=limit)
        if os.name == Host.POSIX:
            with self._open_parent(relative) as directory_fd:
                before = os.stat(relative.name, dir_fd=directory_fd, follow_symlinks=False)
                return _read_resource_file(absolute, before, max_bytes=limit, directory_fd=directory_fd)
        with WindowsSnapshotRoot(self.root) as windows_root:
            return _read_resource_file(absolute, absolute.lstat(), max_bytes=limit, windows_root=windows_root)

    @contextmanager
    def _open_parent(self, relative: PurePath, *, create_parents: bool = False) -> Iterator[int]:
        directory_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            for part in relative.parts[:-1]:
                if create_parents:
                    with suppress(FileExistsError):
                        os.mkdir(part, mode=0o755, dir_fd=directory_fd)
                child_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = child_fd
            yield directory_fd
        finally:
            os.close(directory_fd)

    def load_connection_profile(self, descriptor_dir: Path, environment: str) -> dict[str, str]:
        from datamimic_ce.engine.dsl.parsers.input.properties import parse_properties
        from datamimic_ce.engine.dsl.parsers.input.resource import resource_reader_active, resource_reader_scope

        if not re.fullmatch(r"(?!\.{1,2}\Z)[^/\\]+", environment):
            raise ValueError("environment must name one workspace-local profile")
        profile = descriptor_dir / "conf" / f"{environment}.env.properties"
        if not profile.is_relative_to(self.root):
            raise ValueError("connection profile resolves outside the authoring workspace")
        # Inside a bounded run the active reader also records the profile as a file the proof read.
        try:
            with nullcontext() if resource_reader_active() else resource_reader_scope(self.read_resource_bytes):
                return parse_properties(profile)
        except FileNotFoundError:
            return {}


@dataclass(frozen=True)
class AuthoringWorkspaceContext(WorkspaceReader):
    """The editable workspace adds publication to the shared project reader."""

    def create_editable_project_file(self, path: PurePosixPath, content: bytes, *, max_bytes: int) -> None:
        """Publish a complete new file atomically, without following links or replacing a target."""
        if os.name != Host.POSIX:
            raise ValueError("descriptor creation requires a POSIX workspace")
        relative = validate_editable_project_path(path)
        if len(content) > max_bytes:
            raise ValueError("descriptor exceeds the project file size limit")
        with self._open_parent(relative, create_parents=True) as directory_fd:
            temporary = f".datamimic-create-{secrets.token_hex(16)}"
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory_fd)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(content)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.link(
                    temporary, relative.name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False
                )
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=directory_fd)

    def replace_editable_project_file(
        self, path: PurePosixPath, previous: bytes, updated: bytes, *, max_bytes: int
    ) -> bool:
        """Serialize cooperating edits and atomically replace an existing POSIX workspace file."""
        if os.name != Host.POSIX:
            raise ValueError("descriptor editing requires a POSIX workspace")
        import fcntl

        relative = Path(*validate_editable_project_path(path).parts)
        if len(updated) > max_bytes:
            raise ValueError("replacement exceeds the project file size limit")
        with self._open_parent(relative) as directory_fd:
            fcntl.flock(directory_fd, fcntl.LOCK_EX)
            name = relative.name
            current = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
            if _read_resource_file(relative, current, max_bytes=max_bytes, directory_fd=directory_fd) != previous:
                return False
            temporary = f".datamimic-edit-{secrets.token_hex(16)}"
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=directory_fd)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    os.fchmod(stream.fileno(), stat.S_IMODE(current.st_mode) & 0o777)
                    stream.write(updated)
                    stream.flush()
                    os.fsync(stream.fileno())
                if not _same_file(current, os.stat(name, dir_fd=directory_fd, follow_symlinks=False)):
                    return False
                os.replace(temporary, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd)
                return True
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=directory_fd)


def _normalise_windows_target(value: str) -> str | None:
    """Translate extended-length paths to their ordinary spelling; reject device namespaces."""
    if value.startswith("\\\\.\\"):
        return None
    if not value.startswith("\\\\?\\"):
        return value
    if unc := EXTENDED_UNC.match(value):
        return "\\\\" + value[unc.end() :]
    tail = value[4:]
    windows = PureWindowsPath(tail)
    if re.fullmatch(r".:", windows.drive, re.DOTALL) and windows.root:
        return tail
    return None


def file_target_check(
    root: Path, descriptor_dir: Path, *, follow_links: bool = True
) -> Callable[[Path, DescriptorLocation, str], Path]:
    """Check the effective file destination against the workspace before it is opened or created."""

    # Lint uses lexical paths only. The child checks the resolved destination against its private copy.
    def resolve(path: Path) -> Path:
        return path.resolve() if follow_links else Path(os.path.abspath(path))

    on_windows = os.name == Host.WINDOWS
    if on_windows:
        root_name = _normalise_windows_target(str(root))
        descriptor_name = _normalise_windows_target(str(descriptor_dir))
        if root_name is None or descriptor_name is None:
            raise ValueError("File-target workspace cannot use a device namespace")
        root, descriptor_dir = Path(root_name), Path(descriptor_name)
    root = resolve(root)

    def check(path: Path, location: DescriptorLocation, declared: str) -> Path:
        # A foreign spelling must not become a literal POSIX filename. Reject drive-relative and UNC syntax
        # without consulting a drive's working directory or a network share.
        original_path = str(path)
        comparison = _normalise_windows_target(declared) if on_windows else declared
        path_text = _normalise_windows_target(original_path) if on_windows else original_path
        if comparison is None or path_text is None:
            raise outside_write_error(declared, location=location)
        windows = PureWindowsPath(comparison)
        foreign = (not on_windows and ntpath.sep in comparison) or (
            bool(windows.drive) and (not on_windows or not windows.root or windows.drive.startswith("\\\\"))
        )
        if not foreign:
            try:
                target = resolve(descriptor_dir / path_text)
                if target != root and target.is_relative_to(root):
                    if on_windows and original_path.startswith("\\\\?\\"):
                        resolved_name = str(target)
                        if resolved_name.startswith("\\\\"):
                            return Path("\\\\?\\UNC\\" + resolved_name[2:])
                        return Path("\\\\?\\" + resolved_name)
                    return target
            except (OSError, RuntimeError, ValueError):
                pass  # An unresolvable target cannot be proved to be inside.
        raise outside_write_error(declared, location=location)

    return check
