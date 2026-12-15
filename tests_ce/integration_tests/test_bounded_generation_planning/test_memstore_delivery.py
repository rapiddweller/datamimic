# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Compare planned readback with the actual recipient of a multi-target write."""

import json
from pathlib import Path, PurePosixPath

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.contracts import LintRequest, ReadyBuild, RejectedBuild, RunRequest
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest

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


@pytest.mark.parametrize("targets", ["CSV", "CSV, archive", "archive, CSV()", "'CSV', archive"])
def test_a_memstore_name_cannot_hide_a_file_exporter(project_dir: Path, targets: str) -> None:
    xml = (project_dir / "exporter_collision.xml").read_text(encoding="utf-8")
    (project_dir / ENTRY).write_text(xml.replace("CSV, archive", targets), encoding="utf-8")
    acceptance = project_dir / "acceptance" / "build.json"
    contract = json.loads(acceptance.read_text(encoding="utf-8"))
    contract["expectations"] = [contract["expectations"][0]]
    acceptance.write_text(json.dumps(contract), encoding="utf-8")

    app = create_authoring_application(project_dir, descriptor_path=ENTRY)
    default = app.build()
    assert isinstance(default, ReadyBuild), default.diagnostics
    assert "output/" in default.verification.smoke_export.reason
    contract["verification"] = {"smoke_export": True}
    acceptance.write_text(json.dumps(contract), encoding="utf-8")
    checked = app.build()
    assert isinstance(checked, ReadyBuild), checked.diagnostics
    smoke = checked.verification.smoke_export
    assert smoke.applicable_exporters == smoke.attempted_exporters == 1
    assert smoke.failed_exporters == 0
    assert not (project_dir / "output").exists()

    # The variable read requires delivery to the store. A normal run must also publish the file.
    run = DataMimicTest(test_dir=project_dir, filename=ENTRY.name, capture_test_result=True)
    run.test_with_timer()
    assert run.capture_result() == {"orders": [{"id": 1}, {"id": 2}]}
    output = project_dir / "output" / run.task_id / "order.csv"
    assert output.read_text(encoding="utf-8-sig").splitlines() == ["id", "1", "2"]
