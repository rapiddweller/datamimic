# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Compare planned readback with the actual recipient of a multi-target write."""

from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import LintRequest, ReadyBuild, RejectedBuild, RunRequest

ENTRY = PurePosixPath("datamimic.xml")


@pytest.mark.parametrize("targets", ["live, archive", "archive, live", "live, archive(), 'archive'"])
def test_build_and_dry_run_agree_on_the_one_store_that_received_rows(project_dir: Path, targets: str) -> None:
    path = project_dir / ENTRY
    xml = path.read_text(encoding="utf-8").replace("live, archive", targets)
    path.write_text(xml, encoding="utf-8")
    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    assert app.lint(LintRequest(xml=xml)).ok
    run = app.dry_run(RunRequest(xml=xml, descriptor_path=ENTRY, max_count=3))
    assert run.ok, run.diagnostics
    build = app.build()
    assert isinstance(build, ReadyBuild), build.diagnostics
    assert build.verification.smoke_export.reason == "Smoke export was not requested"
    for products in (run.products, build.evidence):
        assert [(p.name, p.rows) for p in products] == [
            ("orders", ({"id": 1}, {"id": 2})),
            ("report", ({"order_id": 1},)),
        ]


def test_build_rejects_a_read_from_the_unselected_target(project_dir: Path) -> None:
    path = project_dir / ENTRY
    xml = path.read_text(encoding="utf-8").replace('source="archive"', 'source="live"')
    path.write_text(xml, encoding="utf-8")
    build = create_authoring_application(project_dir, descriptor_path=ENTRY).build()
    assert isinstance(build, RejectedBuild)
    assert "No product writes the memstore entity" in build.diagnostics[0].message
    assert not build.evidence


@pytest.mark.parametrize(("store", "warning"), [("archive", False), ("live", True)])
def test_lint_credits_only_the_actual_producer(project_dir: Path, store: str, warning: bool) -> None:
    xml = (project_dir / ENTRY).read_text(encoding="utf-8").split('<generate name="report"')[0]
    xml += f'<generate name="reader" count="2" source="{store}" sourceEntity="order" distribution="ordered"/></setup>'
    result = create_authoring_application(project_dir, descriptor_path=ENTRY).lint(LintRequest(xml=xml))
    assert result.ok
    assert any(d.rule == "DM316" for d in result.diagnostics) is warning
