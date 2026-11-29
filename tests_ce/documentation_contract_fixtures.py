# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _projects(path: Path) -> list[tuple[str, dict]]:
    """Each documented project: an ``xml`` entry block followed by its ``json`` acceptance block."""
    text = path.read_text()
    entries = re.findall(r"```xml\n(.*?)```", text, re.DOTALL)
    acceptances = [json.loads(block) for block in re.findall(r"```json\n(.*?)```", text, re.DOTALL)]
    assert len(entries) == len(acceptances)
    return list(zip(entries, acceptances, strict=True))


def _build(project: tuple[str, dict], workspace: Path) -> dict:
    """Build a documented project with the public CLI, ``python -m datamimic_ce.interfaces.cli``, in a child process."""
    entry, acceptance = project
    (workspace / "datamimic.xml").write_text(entry, encoding="utf-8")
    (workspace / "acceptance").mkdir()
    (workspace / "acceptance" / "build.json").write_text(json.dumps(acceptance), encoding="utf-8")
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(ROOT), os.environ.get("PYTHONPATH"))))}
    result = subprocess.run(
        [sys.executable, "-m", "datamimic_ce.interfaces.cli", "authoring", "build", str(workspace)],
        cwd=workspace,
        env=environment,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=300,
        check=False,
    )
    payload = json.loads(result.stdout)
    assert result.returncode == (0 if payload["outcome"] == "ready" else 1), (result.stdout, result.stderr)
    return payload
