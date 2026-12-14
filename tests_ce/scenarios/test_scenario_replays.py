# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import os
from fnmatch import fnmatch
from pathlib import Path

import pytest

from tests_ce import scenario_fixtures as scenarios


@pytest.mark.parametrize("directory", scenarios.DIRECTORIES, ids=lambda path: path.name)
def test_scenario_builds_runs_and_replays(directory: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    scenario = scenarios.load(directory)
    if os.name == "nt" and directory.name == "s75_pseudonymize_exports":
        # A 208-character project keeps inputs and published outputs within MAX_PATH (about 250) while the
        # staging path of safe_customers exceeds it (about 262).
        padding = max(1, 208 - len(str(tmp_path / directory.name)) - 1)
        tmp_path /= "x" * padding
    project = scenarios.copy_project(directory, tmp_path / directory.name)
    monkeypatch.chdir(project)  # file and SQLite products resolve against the working directory

    built = scenarios.build(project)
    scenarios.assert_outcome(built, scenario)

    first = scenarios.run(project)
    counts = {name: len(rows) for name, rows in first.items() if name in scenario.products}
    assert counts == scenario.products
    assert scenarios.run(project) == first, "a second run with the same seed must give identical rows"
    if scenario.exports:
        exported = [path.relative_to(project).as_posix() for path in (project / "output").rglob("*") if path.is_file()]
        assert all(any(fnmatch(path, pattern) for path in exported) for pattern in scenario.exports), exported
    # Exported files must not change the next Build outcome.
    scenarios.assert_outcome(scenarios.build(project), scenario)
