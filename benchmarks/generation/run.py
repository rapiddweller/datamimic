# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Repeatable generation speed baseline runner for DATAMIMIC CE."""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import logging
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path

from datamimic_ce.engine.dsl.vocabulary.constants.exporter_constants import (
    EXPORTER_CSV,
    EXPORTER_DBUNIT,
    EXPORTER_FIXED_WIDTH,
    EXPORTER_JSON,
    EXPORTER_OUTPUT_DIR,
    EXPORTER_TXT,
    EXPORTER_XLSX,
    EXPORTER_XML,
)
from datamimic_ce.engine.runtime.api import create_run_session
from datamimic_ce.engine.runtime.contracts import RunRequest

BENCHMARK_DIR = Path(__file__).resolve().parent
DEFAULT_WORKLOADS_DIR = BENCHMARK_DIR / "workloads"
DEFAULT_BUDGET_PATH = BENCHMARK_DIR / "budget.json"
SCHEMA_VERSION = "1.0"
FILE_EXPORTER_TARGETS = frozenset(
    {
        EXPORTER_CSV,
        EXPORTER_JSON,
        EXPORTER_XML,
        EXPORTER_TXT,
        EXPORTER_XLSX,
        EXPORTER_DBUNIT,
        EXPORTER_FIXED_WIDTH,
    }
)


@dataclass(frozen=True)
class BudgetEntry:
    max_median_seconds: float
    min_rows_per_sec: float | None = None


@dataclass(frozen=True)
class BudgetConfig:
    reference_environment: str
    calibration_note: str
    workloads: dict[str, BudgetEntry]


@dataclass(frozen=True)
class EnvironmentInfo:
    python_version: str
    platform: str
    cpu_count: int | None
    git_sha: str | None


@dataclass(frozen=True)
class WorkloadResult:
    name: str
    rows: int
    median_seconds: float
    min_seconds: float
    rows_per_sec: float
    peak_mb: float
    digest_sha256: str
    digest_match: bool
    budget_status: str
    budget_reason: str | None
    iteration_seconds: list[float]


@dataclass(frozen=True)
class BenchmarkReport:
    schema_version: str
    iterations: int
    warmup: int
    scale: float
    environment: EnvironmentInfo
    results: list[WorkloadResult]


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run repeatable DATAMIMIC CE generation speed benchmarks.")
    parser.add_argument("--iterations", type=int, default=3, help="Number of measured iterations per workload.")
    parser.add_argument("--warmup", type=int, default=1, help="Number of unmeasured warmup iterations per workload.")
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="Positive multiplier applied to literal count= attributes in temp descriptor copies.",
    )
    parser.add_argument(
        "--compare-output", type=Path, help="Require the same workload names, row counts and digests as a saved report."
    )
    parser.add_argument("--output", type=Path, default=None, help="Optional path to write the JSON report.")
    parser.add_argument(
        "--budget",
        type=Path,
        default=DEFAULT_BUDGET_PATH,
        help="Path to the budget JSON file (default: benchmarks/generation/budget.json).",
    )
    parser.add_argument(
        "--check-budget",
        action="store_true",
        help="Exit non-zero if any workload violates its budget entry.",
    )
    parser.add_argument(
        "--workloads",
        type=str,
        default="",
        help="Comma-separated substring filter for workload names.",
    )
    args = parser.parse_args(argv)
    if (
        args.compare_output
        and args.output
        and (
            args.compare_output.resolve() == args.output.resolve()
            or (args.compare_output.exists() and args.output.exists() and args.output.samefile(args.compare_output))
        )
    ):
        parser.error("--output must not overwrite --compare-output")
    if args.iterations < 1:
        parser.error("--iterations must be >= 1")
    if args.warmup < 0:
        parser.error("--warmup must be >= 0")
    if args.scale <= 0:
        parser.error("--scale must be > 0")
    return args


def _git_sha() -> str | None:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=BENCHMARK_DIR,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = completed.stdout.strip()
    return sha or None


def _collect_environment() -> EnvironmentInfo:
    return EnvironmentInfo(
        python_version=platform.python_version(),
        platform=platform.platform(),
        cpu_count=os.cpu_count(),
        git_sha=_git_sha(),
    )


def _discover_workloads(workloads_dir: Path, filters: tuple[str, ...]) -> list[Path]:
    all_xml = sorted(workloads_dir.glob("*.xml"))
    if not filters:
        return all_xml
    return [path for path in all_xml if any(token in path.stem for token in filters)]


def _load_budget(budget_path: Path) -> BudgetConfig | None:
    if not budget_path.exists():
        return None
    raw = json.loads(budget_path.read_text(encoding="utf-8"))
    raw_workloads = raw.get("workloads", {})
    entries: dict[str, BudgetEntry] = {}
    for name, spec in raw_workloads.items():
        min_rps = spec.get("min_rows_per_sec")
        entries[str(name)] = BudgetEntry(
            max_median_seconds=float(spec["max_median_seconds"]),
            min_rows_per_sec=float(min_rps) if min_rps is not None else None,
        )
    return BudgetConfig(
        reference_environment=str(raw.get("reference_environment", "")),
        calibration_note=str(raw.get("calibration_note", "")),
        workloads=entries,
    )


def _uses_file_exporter(xml_path: Path) -> bool:
    tree = ET.parse(xml_path)
    for elem in tree.iter():
        if elem.tag not in {"generate", "iterate"}:
            continue
        target_attr = elem.attrib.get("target", "")
        targets = {part.strip() for part in target_attr.split(",") if part.strip()}
        if targets & FILE_EXPORTER_TARGETS:
            return True
    return False


def _scale_descriptor(xml_path: Path, scale: float) -> None:
    if scale == 1.0:
        return
    tree = ET.parse(xml_path)
    changed = False
    for elem in tree.iter():
        if elem.tag not in {"generate", "iterate"}:
            continue
        raw_count = elem.attrib.get("count")
        if raw_count is None or not raw_count.isdigit():
            continue
        scaled = max(1, round(int(raw_count) * scale))
        elem.attrib["count"] = str(scaled)
        changed = True
    if changed:
        tree.write(xml_path, encoding="utf-8", xml_declaration=False)


def _digest_captured_rows(captured: dict[str, list[object]]) -> tuple[int, str]:
    hasher = hashlib.sha256()
    total_rows = 0
    for product_name in sorted(captured):
        rows = captured[product_name]
        total_rows += len(rows)
        hasher.update(product_name.encode("utf-8"))
        hasher.update(b"\n")
        for row in rows:
            encoded = json.dumps(row, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
            hasher.update(encoded)
            hasher.update(b"\n")
    return total_rows, hasher.hexdigest()


def _count_exported_rows(files: list[Path]) -> int:
    csv_files = [path for path in files if path.suffix.lower() == ".csv"]
    if csv_files:
        total = 0
        for path in csv_files:
            with path.open("r", encoding="utf-8") as handle:
                lines = sum(1 for _ in handle)
            total += max(0, lines - 1)
        return total

    json_files = [path for path in files if path.suffix.lower() == ".json"]
    if json_files:
        total = 0
        for path in json_files:
            content = path.read_text(encoding="utf-8").strip()
            if not content:
                continue
            parsed = json.loads(content)
            if isinstance(parsed, list):
                total += len(parsed)
            else:
                total += 1
        return total

    return 0


def _digest_exported_files(output_dir: Path) -> tuple[int, str]:
    if not output_dir.exists():
        raise RuntimeError(f"Expected export directory {output_dir} was not created")
    files = sorted(path for path in output_dir.rglob("*") if path.is_file())
    if not files:
        raise RuntimeError(f"No exported files found under {output_dir}")
    hasher = hashlib.sha256()
    for path in files:
        rel_path = path.relative_to(output_dir).as_posix()
        hasher.update(rel_path.encode("utf-8"))
        hasher.update(b"\0")
        with path.open("rb") as handle:
            while chunk := handle.read(65536):
                hasher.update(chunk)
        hasher.update(b"\0")
    return _count_exported_rows(files), hasher.hexdigest()


def _run_single_iteration(
    workload_path: Path,
    *,
    workloads_dir: Path,
    export_mode: bool,
    scale: float,
    task_id: str,
) -> tuple[float, float, int, str]:
    with tempfile.TemporaryDirectory(prefix=f"dm_bench_{workload_path.stem}_") as tmp_dir:
        run_workloads_dir = Path(tmp_dir) / "workloads"
        shutil.copytree(workloads_dir, run_workloads_dir)
        descriptor_copy = run_workloads_dir / workload_path.name
        _scale_descriptor(descriptor_copy, scale)

        session = create_run_session(
            RunRequest(
                descriptor_path=descriptor_copy,
                task_id=task_id,
                test_mode=not export_mode,
                log_level=logging.WARNING,
            )
        )
        gc.collect()
        tracemalloc.start()
        start = time.perf_counter()
        try:
            session.execute()
            elapsed = time.perf_counter() - start
            _, peak_bytes = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        if export_mode:
            rows, digest = _digest_exported_files(run_workloads_dir / EXPORTER_OUTPUT_DIR)
        else:
            captured = session.capture_test_result()
            if captured is None:
                raise RuntimeError(f"Test result capture returned None for workload {workload_path.stem}")
            rows, digest = _digest_captured_rows(captured)

    return elapsed, peak_bytes / (1024 * 1024), rows, digest


def _evaluate_budget(
    name: str,
    *,
    median_seconds: float,
    rows_per_sec: float,
    budget: BudgetConfig | None,
) -> tuple[str, str | None]:
    if budget is None:
        return "no_budget", None
    entry = budget.workloads.get(name)
    if entry is None:
        return "missing", f"{name}: missing from budget file"
    if median_seconds > entry.max_median_seconds:
        return (
            "over_time",
            f"{name}: median {median_seconds:.4f}s exceeded max_median_seconds {entry.max_median_seconds:.4f}s",
        )
    if entry.min_rows_per_sec is not None and rows_per_sec < entry.min_rows_per_sec:
        return (
            "low_tput",
            f"{name}: {rows_per_sec:.1f} rows/s fell below min_rows_per_sec {entry.min_rows_per_sec:.1f}",
        )
    return "pass", None


def _run_workload(
    workload_path: Path,
    *,
    workloads_dir: Path,
    iterations: int,
    warmup: int,
    scale: float,
    budget: BudgetConfig | None,
) -> WorkloadResult:
    name = workload_path.stem
    export_mode = _uses_file_exporter(workload_path)

    for idx in range(warmup):
        _run_single_iteration(
            workload_path,
            workloads_dir=workloads_dir,
            export_mode=export_mode,
            scale=scale,
            task_id=f"bench-{name}-warmup-{idx}",
        )

    timings: list[float] = []
    peaks_mb: list[float] = []
    row_counts: list[int] = []
    digests: list[str] = []

    for idx in range(iterations):
        elapsed, peak_mb, rows, digest = _run_single_iteration(
            workload_path,
            workloads_dir=workloads_dir,
            export_mode=export_mode,
            scale=scale,
            task_id=f"bench-{name}-iter-{idx}",
        )
        timings.append(elapsed)
        peaks_mb.append(peak_mb)
        row_counts.append(rows)
        digests.append(digest)

    median_s = statistics.median(timings)
    min_s = min(timings)
    rows = row_counts[0]
    digest = digests[0]
    digest_match = len(set(digests)) == 1 and len(set(row_counts)) == 1
    rows_per_sec = rows / median_s if median_s > 0 else 0.0
    peak_mb = max(peaks_mb)
    budget_status, budget_reason = _evaluate_budget(
        name,
        median_seconds=median_s,
        rows_per_sec=rows_per_sec,
        budget=budget,
    )
    return WorkloadResult(
        name=name,
        rows=rows,
        median_seconds=round(median_s, 6),
        min_seconds=round(min_s, 6),
        rows_per_sec=round(rows_per_sec, 2),
        peak_mb=round(peak_mb, 2),
        digest_sha256=digest,
        digest_match=digest_match,
        budget_status=budget_status,
        budget_reason=budget_reason,
        iteration_seconds=[round(value, 6) for value in timings],
    )


def _compare_output(reference: Path, report: BenchmarkReport) -> list[str]:
    """Compare generated data only. Timing and memory vary across machines."""
    try:
        saved = json.loads(reference.read_text(encoding="utf-8"))
        if saved["schema_version"] != report.schema_version or saved["scale"] != report.scale:
            return [f"{reference}: report version or workload scale differs"]
        expected = {}
        for entry in saved["results"]:
            name = entry["name"]
            if not isinstance(name, str) or name in expected or entry["digest_match"] is not True:
                return [f"{reference}: invalid, duplicate or non-deterministic workload {name!r}"]
            expected[name] = (entry["rows"], entry["digest_sha256"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        return [f"Cannot read benchmark report {reference}: {error}"]

    failures = []
    for result in report.results:
        baseline = expected.pop(result.name, None)
        if baseline is None:
            failures.append(f"{result.name}: missing from reference")
        elif baseline != (result.rows, result.digest_sha256):
            failures.append(f"{result.name}: row count or output digest differs from reference")
    failures.extend(f"{name}: missing from current run" for name in expected)
    return failures


def _format_table(results: list[WorkloadResult]) -> str:
    headers = ("workload", "rows", "median_s", "min_s", "rows/s", "peak_mb", "repeat_ok", "budget")
    rows = [
        (
            res.name,
            str(res.rows),
            f"{res.median_seconds:.4f}",
            f"{res.min_seconds:.4f}",
            f"{res.rows_per_sec:.1f}",
            f"{res.peak_mb:.2f}",
            "n/a" if len(res.iteration_seconds) == 1 else "yes" if res.digest_match else "NO",
            res.budget_status,
        )
        for res in results
    ]
    widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(len(headers))]
    lines = ["  ".join(headers[i].ljust(widths[i]) for i in range(len(headers)))]
    lines.append("  ".join("-" * width for width in widths))
    for row in rows:
        lines.append("  ".join(row[i].ljust(widths[i]) for i in range(len(headers))))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    filters = tuple(token.strip() for token in args.workloads.split(",") if token.strip())
    workloads = _discover_workloads(DEFAULT_WORKLOADS_DIR, filters)
    if not workloads:
        print(f"No workloads matched filter {args.workloads!r} in {DEFAULT_WORKLOADS_DIR}", file=sys.stderr)
        return 1

    budget = _load_budget(args.budget)
    if args.check_budget and budget is None:
        print(f"Budget file not found: {args.budget}", file=sys.stderr)
        return 1

    env_info = _collect_environment()
    results = [
        _run_workload(
            path,
            workloads_dir=DEFAULT_WORKLOADS_DIR,
            iterations=args.iterations,
            warmup=args.warmup,
            scale=args.scale,
            budget=budget,
        )
        for path in workloads
    ]

    report = BenchmarkReport(
        schema_version=SCHEMA_VERSION,
        iterations=args.iterations,
        warmup=args.warmup,
        scale=args.scale,
        environment=env_info,
        results=results,
    )

    failures = _compare_output(args.compare_output, report) if args.compare_output else []
    print(_format_table(results))
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")

    for res in results:
        if not res.digest_match:
            failures.append(f"{res.name}: non-deterministic output digest across measured iterations")
        if args.check_budget and res.budget_status != "pass":
            failures.append(res.budget_reason or f"{res.name}: budget check failed ({res.budget_status})")

    if failures:
        for message in failures:
            print(f"FAIL: {message}", file=sys.stderr)
        return 1
    if args.compare_output:
        print(f"Output matches {args.compare_output} for {len(results)} workloads.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
