# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Prove the generated architecture guide has a deterministic drift check."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "script/architecture_study/check_generated_guide.py"


def _check(expected: Path, generated: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECKER), str(expected), str(generated)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_identical_guides_pass(tmp_path: Path) -> None:
    expected = tmp_path / "guide.md"
    generated = tmp_path / "generated.md"
    expected.write_text("# Architecture guide\n\nOne declared fact.\n", encoding="utf-8")
    generated.write_text(expected.read_text(encoding="utf-8"), encoding="utf-8")
    assert _check(expected, generated).returncode == 0


def test_crlf_worktree_copy_does_not_count_as_drift(tmp_path: Path) -> None:
    expected = tmp_path / "guide.md"
    generated = tmp_path / "generated.md"
    text = "# Architecture guide\n\nOne declared fact.\n"
    expected.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    generated.write_text(text, encoding="utf-8")
    assert _check(expected, generated).returncode == 0


def test_changed_guide_is_a_negative_control(tmp_path: Path) -> None:
    expected = tmp_path / "guide.md"
    generated = tmp_path / "generated.md"
    expected.write_text("# Architecture guide\n\nOne declared fact.\n", encoding="utf-8")
    generated.write_text("# Architecture guide\n\nA different fact.\n", encoding="utf-8")
    result = _check(expected, generated)
    assert result.returncode == 1
    assert "architecture guide is out of date" in result.stderr
    assert "-One declared fact." in result.stderr
    assert "+A different fact." in result.stderr
