# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Prove the canonical contract formatter checks, writes and stays idempotent."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMATTER = ROOT / "script/format_contracts.py"
CONTRACT_NAME = "architecture-contract.json"


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(FORMATTER), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def test_checked_in_contracts_are_canonical() -> None:
    result = _run(ROOT, "--check")
    assert result.returncode == 0, result.stderr


def test_non_canonical_contract_is_a_negative_control(tmp_path: Path) -> None:
    (tmp_path / CONTRACT_NAME).write_text('{"schema_version":"3.23.0","components":[]}\n', encoding="utf-8")
    result = _run(tmp_path, "--check")
    assert result.returncode == 1
    assert CONTRACT_NAME in result.stderr


def test_format_write_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / CONTRACT_NAME
    document = {"schema_version": "3.23.0", "components": [{"id": "C-ONE"}]}
    path.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")

    first = _run(tmp_path)
    assert first.returncode == 0, first.stderr
    canonical = path.read_text(encoding="utf-8")
    assert canonical == json.dumps(document, indent=2, ensure_ascii=False) + "\n"

    second = _run(tmp_path)
    assert second.returncode == 0, second.stderr
    assert path.read_text(encoding="utf-8") == canonical
    assert _run(tmp_path, "--check").returncode == 0
