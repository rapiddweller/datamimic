# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Windows IDE lifecycle: installed consoles, Unicode workspaces, stdio shutdown and crash cleanup."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

import psutil
import pytest

from tests_ce.authoring_project import build_document, write_project

pytestmark = pytest.mark.skipif(os.name != "nt", reason="requires real Windows consoles and job objects")

_BACKEND = Path(__file__).with_name("windows_ide_backend.py")


def _console(name: str) -> Path:
    # shutil.which applies PATHEXT, so the Windows console is datamimic(.exe), not a bare filename guess.
    found = shutil.which(name, path=str(Path(sys.executable).parent))
    assert found is not None, f"{name} console script not installed next to {sys.executable}"
    return Path(found)


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "IDE project ünicode"
    root.mkdir()
    return root


def _cmdline(process: psutil.Process) -> str:
    try:
        return " ".join(process.cmdline())
    except psutil.Error:
        return ""


def _children(pid: int) -> list[psutil.Process]:
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return []


def _alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _wait_until(condition, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


def _bounded_children(pid: int) -> list[psutil.Process]:
    return [child for child in _children(pid) if "bounded_executor_child" in _cmdline(child)]


def _run_children(pid: int) -> list[psutil.Process]:
    return [child for child in _children(pid) if "-m datamimic_ce.interfaces.cli run" in _cmdline(child)]


class _StdioBackend:
    """Drive the installed MCP console over raw JSON-RPC, as an IDE client does."""

    def __init__(self, root: Path) -> None:
        self.errors: list[str] = []
        self._messages: dict[int, dict] = {}
        self.process = subprocess.Popen(
            [str(_console("datamimic-mcp")), "--transport", "stdio", "--workspace-root", str(root)],
            cwd=root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            bufsize=1,
        )
        threading.Thread(target=self._read_stdout, daemon=True).start()
        threading.Thread(target=self._read_stderr, daemon=True).start()
        self.send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "windows-ide-proof", "version": "1"},
                },
            }
        )
        self.reply(1)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _read_stdout(self) -> None:
        assert self.process.stdout is not None
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            identifier = message.get("id")
            if isinstance(identifier, int):
                self._messages[identifier] = message

    def _read_stderr(self) -> None:
        assert self.process.stderr is not None
        for line in self.process.stderr:
            self.errors.append(line)

    def send(self, message: dict) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def reply(self, identifier: int, seconds: float = 20) -> dict:
        assert _wait_until(lambda: identifier in self._messages, seconds), (identifier, self.errors)
        return self._messages[identifier]

    def call(self, identifier: int, name: str, arguments: dict) -> dict:
        self.send(
            {
                "jsonrpc": "2.0",
                "id": identifier,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        content = self.reply(identifier)["result"]["content"]
        return json.loads(content[0]["text"])

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=10)
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            if stream is not None and not stream.closed:
                stream.close()


def _reap(processes: list[psutil.Process]) -> None:
    for process in processes:
        if _alive(process):
            with suppress(psutil.Error):
                process.kill()


def _assert_released(root: Path, suffix: str, children: list[psutil.Process]) -> None:
    """Separate a CE process leak from a generic Windows file-lock failure."""
    leaked = [(child.pid, _cmdline(child)) for child in children if _alive(child)]
    assert not leaked, f"CE processes survived the backend kill: {leaked}"
    moved = root.with_name(root.name + suffix)
    try:
        root.rename(moved)
    except OSError as error:
        if getattr(error, "winerror", None) == 32:
            raise AssertionError(
                f"project rename failed with WinError 32 but no captured CE child is alive; "
                f"this is not proof of a CE leak (a loaded DLL/.pyd can hold the path): {error}"
            ) from error
        raise
    assert moved.is_dir()


def test_installed_consoles_are_discoverable_from_a_path_with_spaces_and_unicode(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    assert _console("datamimic").suffix.lower() == ".exe"
    assert _console("datamimic-mcp").suffix.lower() == ".exe"
    result = subprocess.run(
        [str(_console("datamimic")), "authoring", "version"],
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0 and result.stderr == "", result
    assert json.loads(result.stdout)["build_protocol"] == "5.0"


def test_stdio_backend_shuts_down_cleanly_and_releases_the_workspace(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    backend = _StdioBackend(root)
    try:
        assert backend.call(2, "datamimic_version", {})["build_protocol"] == "5.0"
        assert backend.process.stdin is not None
        backend.process.stdin.close()
        assert backend.process.wait(timeout=15) == 0
        assert _children(backend.process.pid) == []
        _assert_released(root, " after shutdown", [])
    finally:
        backend.close()


def test_killing_the_backend_during_build_stops_the_tree_and_unlocks_the_project(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    expectations = [{"kind": "exact_count", "subject": {"kind": "product", "product": "items"}, "count": 2000}]
    write_project(root, build_document(count=2000, exporter=False), expectations=expectations)
    backend = _StdioBackend(root)
    children: list[psutil.Process] = []
    try:
        backend.send(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "datamimic_build", "arguments": {"project": str(root)}},
            }
        )
        assert _wait_until(lambda: bool(_bounded_children(backend.process.pid)), 20)
        children = _bounded_children(backend.process.pid)
        # Negative control: the cleanup assertion can only pass if a real bounded child was alive first.
        assert children and all(_alive(child) for child in children)

        backend.process.kill()
        backend.process.wait(timeout=10)

        assert _wait_until(lambda: not [child for child in children if _alive(child)], 10)
        _assert_released(root, " after build kill", children)
    finally:
        backend.close()
        _reap(children)


def test_killing_the_backend_during_run_project_stops_the_tree_and_unlocks_the_project(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    write_project(
        root,
        '<setup rngSeed="7"><generate name="rows" count="1">'
        '<key name="id" generator="IncrementGenerator"/>'
        '<key name="work" script="sum(range(10000000))"/>'
        "</generate></setup>",
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 1}],
    )
    backend = subprocess.Popen(
        [sys.executable, str(_BACKEND), str(root)],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    children: list[psutil.Process] = []
    try:
        assert backend.stdout is not None and backend.stdout.readline().strip() == "ready"
        assert _wait_until(lambda: bool(_run_children(backend.pid)), 20)
        children = _run_children(backend.pid)
        # Negative control: the run really had a child holding the project before the backend was killed.
        assert children and all(_alive(child) for child in children)

        backend.kill()
        backend.wait(timeout=10)

        assert _wait_until(lambda: not [child for child in children if _alive(child)], 10)
        _assert_released(root, " after run kill", children)
    finally:
        if backend.poll() is None:
            backend.kill()
            backend.wait(timeout=10)
        _reap(children)
        for stream in (backend.stdout, backend.stderr):
            if stream is not None and not stream.closed:
                stream.close()
