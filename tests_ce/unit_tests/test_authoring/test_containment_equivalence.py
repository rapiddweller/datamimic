# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Decisions recorded on 3add9aff. Exercise the actual hooks in disposable interpreters."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing, nullcontext
from pathlib import Path

import pytest

from datamimic_ce.authoring.adapters.bounded_executor_child import _contain, _contain_side_effect_writes
from datamimic_ce.authoring.adapters.workspace import (
    AuthoringWorkspaceContext,
    _normalise_windows_target,
    file_target_check,
)
from datamimic_ce.errors import DescriptorLocation, SourceOutsideProjectError


@pytest.mark.parametrize("policy", ["strict", "side"])
def test_audit_decisions(tmp_path: Path, policy: str) -> None:
    subprocess.run([sys.executable, "-B", __file__, policy, str(tmp_path)], check=True, timeout=60)


def _audit_decisions(base: Path, strict: bool) -> None:
    root = base / "Private"
    outside = base / "outside"
    root.mkdir()
    outside.mkdir()
    os.chdir(root)
    if os.name == "posix":
        (root / "link").symlink_to(outside, target_is_directory=True)
    if strict:
        _contain(root, root, ())
    else:
        _contain_side_effect_writes(root)

    processes = (
        "os.exec",
        "os.fork",
        "os.forkpty",
        "os.posix_spawn",
        "os.spawn",
        "os.startfile",
        "os.system",
        "subprocess.Popen",
    )
    mutations = (
        "os.remove",
        "os.rmdir",
        "shutil.rmtree",
        "os.mkdir",
        "os.chmod",
        "os.symlink",
        "os.rename",
        "os.link",
        "os.utime",
        "os.chown",
        "os.truncate",
        "os.chflags",
        "os.setxattr",
        "os.removexattr",
        "shutil.copyfile",
        "shutil.copytree",
        "shutil.move",
    )
    # Each row gives the refusal decision in strict mode and with side effects.
    cases = [
        *((name, (), True, False) for name in processes),
        *((name, (str(outside / "a"), -1, -1, -1), True, True) for name in mutations),
        *((name, (), False, False) for name in ("os.listdir", "sqlite3.connect/handle", "other")),
        ("open", (str(outside / "a"), "r", 0), False, False),
        ("open", (str(outside / "a"), "w", 0), True, True),
        ("open", (str(root / "a"), "w", 0), False, False),
        ("socket.bind", (None, str(outside / "sock")), True, True),
        ("socket.bind", (None, str(root / "sock")), False, False),
        ("socket.bind", (None, b"\0abc"), False, False),
        ("socket.bind", (None, ("localhost", 0)), False, False),
        ("socket.bind", (None, bytearray(b"a")), True, True),
    ]
    databases = [
        (":memory:", False),
        ("file::memory:?cache=shared", False),
        ("file:db?mode=ro", False),
        ("file:db?vfs=unix", False),
        ("file:../outside/db?mode=ro", True),
        ("file:../outside/db?vfs=unix", True),
        ("file:%2e%2e/outside/db", True),
        ("file:db%00", True),
        ("", True),
        ("db", False),
        (str(root / "db"), False),
        ("../outside/db", True),
        (str(outside / "db"), True),
    ]
    if os.name == "posix":
        databases.append(("link/db", True))
    cases.extend(("sqlite3.connect", (name,), False, denied) for name, denied in databases)
    for event, args, strict_denied, side_denied in cases:
        try:
            sys.audit(event, *args)
        except (PermissionError, SourceOutsideProjectError) as error:
            assert isinstance(error, PermissionError if strict else SourceOutsideProjectError)
            denied = True
        else:
            denied = False
        assert denied == (strict_denied if strict else side_denied), (event, args)
    if strict:
        return
    for sql, denied in (
        ("ATTACH 'inside.db' AS db", False),
        ("ATTACH '../outside/blocked.db' AS db", True),
        ("VACUUM INTO 'copy.db'", False),
        ("VACUUM INTO '../outside/blocked.db'", True),
    ):
        with closing(sqlite3.connect(":memory:")) as connection:
            if denied:
                with pytest.raises(sqlite3.DatabaseError) as refusal:
                    connection.execute(sql)
                assert refusal.value.sqlite_errorcode == sqlite3.SQLITE_AUTH
            else:
                connection.execute(sql)
    assert not list(outside.iterdir())


def test_file_targets(tmp_path: Path) -> None:
    root = tmp_path / "Private"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    check = file_target_check(root, root)
    cases = [
        (".", False),
        ("..", False),
        ("../outside/a", False),
        ("a", True),
        ("a/b", True),
        (r"a\b", os.name == "nt"),
        ("a/../b", True),
        ("C:", False),
        ("C:file", False),
        (r"C:\a", False),
        (r"\\server\share\a", False),
        (str(root / "a"), True),
        (str(outside / "a"), False),
        ("../pRIVATE/a", os.name == "nt"),
        ("MiXeD/a", True),
    ]
    if os.name == "posix":
        (root / "link").symlink_to(outside, target_is_directory=True)
        cases.append(("link/a", False))
    for name, allowed in cases:
        with nullcontext() if allowed else pytest.raises(SourceOutsideProjectError):
            check(Path(name), DescriptorLocation("execute"), name)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (r"\\?\uNc\server\share\a", r"\\server\share\a"),
        (r"\\?\C:\a", r"C:\a"),
        (r"\\?\C:a", None),
        (r"\\.\C:\a", None),
        (r"\\?\device", None),
    ],
)
def test_windows_targets(name: str, expected: str | None) -> None:
    assert _normalise_windows_target(name) == expected


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("", False),
        (".", False),
        ("..", False),
        ("...", True),
        ("a/b", False),
        (r"a\b", False),
        ("MiXeD", True),
        ("a.", True),
    ],
)
def test_profile_names(tmp_path: Path, name: str, allowed: bool) -> None:
    with nullcontext() if allowed else pytest.raises(ValueError):
        assert AuthoringWorkspaceContext(tmp_path).load_connection_profile(tmp_path, name) == {}


if __name__ == "__main__":
    _audit_decisions(Path(sys.argv[2]), sys.argv[1] == "strict")
