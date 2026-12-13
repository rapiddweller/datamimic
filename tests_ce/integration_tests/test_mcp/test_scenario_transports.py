# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Compare CE proofs across transports and check the actual S12 delivery (#270)."""

import csv
import hashlib
import json
from pathlib import Path

import pytest
from pydantic import TypeAdapter
from typer.testing import CliRunner

from datamimic_ce.authoring.domain.project_run import ProjectRunResult
from datamimic_ce.authoring.domain.requests import BuildResult
from datamimic_ce.interfaces.cli import app
from tests_ce import scenario_fixtures as scenarios
from tests_ce.authoring_project import matches_scenario_diagnostic
from tests_ce.mcp_stdio_fixtures import anyio_backend as anyio_backend
from tests_ce.mcp_stdio_fixtures import stdio_client


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("scenario", "variant", "path"),
    [
        ("s02_parent_child", "random_child_key", ("product_roles", 1)),
        ("s13_file_projection", "generate_source_copies_columns", ("expectations", 1)),
        ("s15_memstore_row_copy", "producer_has_mark", ("expectations", 2)),
        ("s36_time_series", "time_outside_window", ("expectations", 4)),
        ("s22_file_filter", "where_with_offset", ("descriptor", "datamimic.xml", "/setup/iterate[1]", "line", 5)),
        (
            "s39_sqlite_readback",
            "readback_without_declared_client",
            ("include", "delivery/90_clear.xml", "/setup/generate", "line", 3),
        ),
    ],
)
async def test_cli_and_stdio_build_the_same_project_and_reject_the_same_variant(
    tmp_path: Path, scenario: str, variant: str, path: tuple[str | int, ...]
) -> None:
    source = scenarios.ROOT / scenario
    spec = scenarios.load(source)
    negative = next(case for case in spec.negatives if case.name == variant)
    project = scenarios.copy_project(source, tmp_path / "project")
    contract = TypeAdapter(BuildResult)
    async with stdio_client(tmp_path) as client:
        for rejected in (False, True):
            if rejected:
                scenarios.apply_patch(negative.patch, project)
            cli = CliRunner().invoke(app, ["authoring", "build", str(project)])
            assert cli.exit_code == (1 if rejected else 0), cli.output
            reply = await client.call_tool("datamimic_build", {"project": str(project)})
            result = contract.validate_json(cli.stdout)
            assert result == contract.validate_json(reply.content[0].text)
            if rejected:
                assert result.outcome == "rejected"
                finding = next(
                    item
                    for item in result.diagnostics
                    if item.path == path and matches_scenario_diagnostic(item, negative.diagnostic, negative.issue)
                )
                if path[0] in ("descriptor", "include"):
                    assert finding.location is not None
                    assert (finding.location.file, finding.location.line) == (path[1], path[-1])
                    assert finding.rule == negative.diagnostic
            else:
                scenarios.assert_outcome(result, spec)
                assert {
                    item.name: item.count for item in result.evidence if item.name in spec.products
                } == spec.products
            assert not (project / "output").exists()


@pytest.mark.anyio
async def test_personnel_delivery_matches_the_source_rows_and_replays_across_transports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = scenarios.ROOT / "s12_personnel_approvals"
    products = scenarios.load(source).products
    # Build exposes samples. A separate normal run supplies every row before CSV serialization.
    reference = scenarios.copy_project(source, tmp_path / "reference")
    with monkeypatch.context() as context:
        context.chdir(reference)
        rows = scenarios.run(reference)

    project = scenarios.copy_project(source, tmp_path / "project")
    args = ["authoring", "run-project", str(project)]
    refused = CliRunner().invoke(app, args)
    blocked = ProjectRunResult.model_validate_json(refused.stdout)
    assert refused.exit_code == 1 and blocked.not_run_reason == "side_effects_not_allowed"
    assert [(effect.kind, effect.name) for effect in blocked.required_side_effects] == [
        ("execute", "lib/staffing.scr.py")
    ]
    assert not (project / "output").exists()

    cli = CliRunner().invoke(app, [*args, "--allow-side-effects"])
    assert cli.exit_code == 0, cli.output
    async with stdio_client(tmp_path) as client:
        reply = await client.call_tool("datamimic_run_project", {"project": str(project), "allow_side_effects": True})
    first = ProjectRunResult.model_validate_json(cli.stdout)
    second = ProjectRunResult.model_validate_json(reply.content[0].text)
    assert first.build == second.build == blocked.build
    assert {item.path for item in first.artifacts}.isdisjoint(item.path for item in second.artifacts)
    assert {Path(item.path).name: item.sha256 for item in first.artifacts} == {
        Path(item.path).name: item.sha256 for item in second.artifacts
    }
    for run in (first, second):
        assert run.outcome == "completed" and run.build_outcome == "ready"
        assert run.build_file_mismatches == ()
        files = {Path(item.path).name: project / item.path for item in run.artifacts}
        assert len(files) == len(run.artifacts) == run.artifact_count
        for item in run.artifacts:
            assert hashlib.sha256(files[Path(item.path).name].read_bytes()).hexdigest() == item.sha256
        assert {name for name in files if name.endswith(".csv")} == {f"{name}.csv" for name in products}
        columns = 0
        for name, count in products.items():
            with files[f"{name}.csv"].open(encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle, delimiter="|")
                assert reader.fieldnames == list(rows[name][0])
                columns += len(reader.fieldnames)
                assert len(rows[name]) == count
                assert list(reader) == [
                    {key: "" if value is None else str(value) for key, value in row.items()} for row in rows[name]
                ]
        assert (len(products), columns, sum(products.values())) == (11, 27, 540)
        for name in ("policy", "assignment", "trace", "seat_check", "plan_check"):
            assert json.loads(files[f"{name}.json"].read_text(encoding="utf-8")) == rows[name]
