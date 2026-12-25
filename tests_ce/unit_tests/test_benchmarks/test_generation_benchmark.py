# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Unit tests for the repeatable generation speed baseline runner."""

import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
RUNNER = REPO_ROOT / "benchmarks" / "generation" / "run.py"


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(REPO_ROOT) if not existing_pythonpath else f"{REPO_ROOT}{os.pathsep}{existing_pythonpath}"
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_generation_benchmark_report_and_determinism(tmp_path: Path) -> None:
    report_path = tmp_path / "report.json"
    completed = _run_cli(
        "--iterations",
        "2",
        "--warmup",
        "0",
        "--scale",
        "0.01",
        "--workloads",
        "01_flat_scalar",
        "--output",
        str(report_path),
    )

    assert completed.returncode == 0, f"stdout={completed.stdout}\nstderr={completed.stderr}"
    assert report_path.exists()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["schema_version"] == "1.0"
    assert report["iterations"] == 2
    assert report["warmup"] == 0
    assert report["scale"] == 0.01
    assert set(report["environment"]) >= {"python_version", "platform", "cpu_count", "git_sha"}

    results = report["results"]
    assert len(results) == 1
    entry = results[0]
    assert entry["name"] == "01_flat_scalar"
    assert entry["rows"] > 0
    assert entry["digest_match"] is True
    assert entry["rows_per_sec"] > 0
    assert entry["median_seconds"] >= 0
    assert entry["min_seconds"] <= entry["median_seconds"]
    assert len(entry["digest_sha256"]) == 64
    assert len(entry["iteration_seconds"]) == 2


def test_generation_benchmark_check_budget_fails_when_exceeded(tmp_path: Path) -> None:
    budget_path = tmp_path / "tight_budget.json"
    budget_path.write_text(
        json.dumps(
            {
                "reference_environment": "unit-test",
                "calibration_note": "intentionally impossible budget",
                "workloads": {
                    "01_flat_scalar": {
                        "max_median_seconds": 0.00001,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    completed = _run_cli(
        "--iterations",
        "2",
        "--warmup",
        "0",
        "--scale",
        "0.01",
        "--workloads",
        "01_flat_scalar",
        "--budget",
        str(budget_path),
        "--check-budget",
    )

    assert completed.returncode != 0
    combined = f"{completed.stdout}\n{completed.stderr}"
    assert "01_flat_scalar" in combined
    assert "max_median_seconds" in combined
