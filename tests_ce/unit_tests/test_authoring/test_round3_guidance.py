# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Round-three guidance keeps refusals actionable without leaking descriptor values."""

import json
from pathlib import Path

from typer.testing import CliRunner

from datamimic_ce.authoring.adapters.linter import lint_source
from datamimic_ce.interfaces.cli import app
from tests_ce.authoring_project import build_project, write_project

FIXTURES = Path(__file__).parent / "fixtures"


def _xml(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_list_key_failure_is_actionable_and_redacted(tmp_path: Path) -> None:
    xml = _xml("fx_guidance_list_key.xml")
    write_project(
        tmp_path,
        xml,
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 1}],
    )
    result = CliRunner().invoke(app, ["authoring", "build", str(tmp_path)])
    assert result.exit_code == 1, result.output
    assert "I825" in result.output
    assert "iterable" in result.output
    assert "private_name" not in result.output
    assert "private_value" not in result.output
    diagnostic = json.loads(result.output)["diagnostics"][0]
    assert diagnostic["code"] == "I825"
    assert diagnostic["message"] == "A key script returned an iterable that is not a supported scalar value."
    assert diagnostic["path"] == ["descriptor", "datamimic.xml", "key", "script"]
    assert "nestedKey" in diagnostic["remediation"]
    scalar = xml.replace("['private_value']", "'safe'")
    other = tmp_path / "scalar"
    other.mkdir()
    assert (
        build_project(
            other,
            scalar,
            expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 1}],
        ).outcome
        == "ready"
    )


def test_nested_key_type_and_script_get_concrete_dm218(tmp_path: Path) -> None:
    xml = _xml("fx_guidance_script_nested.xml")
    bad = xml.replace('name="items" script=', 'name="items" type="list" script=')
    findings = [item for item in lint_source(bad).diagnostics if item.rule == "DM218"]
    assert any("Remove type= or script=" in item.fix_hint for item in findings)
    assert not lint_source(xml).diagnostics
    result = build_project(tmp_path, bad)
    assert any(item.rule == "DM218" and "Remove type= or script=" in item.remediation for item in result.diagnostics)


def test_script_list_is_unknown_but_declared_list_can_be_checked(tmp_path: Path) -> None:
    expectation = {
        "kind": "unique",
        "subject": {"kind": "product", "product": "rows", "list_field": "items"},
        "field": "sku",
    }
    script_dir = tmp_path / "script_without_list_check"
    script_dir.mkdir()
    script = build_project(
        script_dir,
        _xml("fx_guidance_script_nested.xml"),
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 1}],
    )
    assert script.outcome == "ready", script.diagnostics
    bad_dir = tmp_path / "script"
    bad_dir.mkdir()
    bad = build_project(bad_dir, _xml("fx_guidance_script_nested.xml"), expectations=[expectation])
    diagnostic = next(item for item in bad.diagnostics if "unknown list field" in item.message)
    assert diagnostic.path[-1] == "list_field"
    assert 'nestedKey type="list"' in diagnostic.remediation
    assert "not lists produced only by a script or source" in diagnostic.remediation
    good_dir = tmp_path / "declared"
    good_dir.mkdir()
    good = build_project(good_dir, _xml("fx_guidance_declared_nested.xml"), expectations=[expectation])
    assert good.outcome == "ready", good.diagnostics
