# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Independent output-shape check for the documented projection pattern."""

import json
import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.interfaces.cli import app

SCENARIO = Path(__file__).parents[2] / "scenarios" / "s22_file_filter"
EXPECTED = {"order_id", "customer_id", "net_cents", "campaign", "channel"}


@pytest.mark.parametrize("extra", [False, True])
def test_real_json_output_exact_field_set(tmp_path: Path, extra: bool) -> None:
    project = tmp_path / "project"
    shutil.copytree(SCENARIO, project)
    if extra:
        descriptor = project / "datamimic.xml"
        xml = descriptor.read_text(encoding="utf-8")
        xml = xml.replace(
            '<key name="net_cents" script="int(amount_cents)"/>',
            '<key name="unexpected" constant="x"/><key name="net_cents" script="int(amount_cents)"/>',
            1,
        )
        descriptor.write_text(xml, encoding="utf-8")
    result = CliRunner().invoke(app, ["run", str(project / "datamimic.xml")])
    assert result.exit_code == 0, result.output
    rows = json.loads((project / "output" / "order_report" / "order_report.json").read_text(encoding="utf-8"))
    assert len(rows) == 3
    if extra:
        assert all(set(row) == EXPECTED | {"unexpected"} for row in rows)
    else:
        assert all(set(row) == EXPECTED for row in rows)
