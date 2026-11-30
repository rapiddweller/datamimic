# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Exercise ArchKeel status coloring without hiding uncertainty."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "script/architecture_study/archkeel_status.py"
spec = importlib.util.spec_from_file_location("archkeel_status", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.mark.parametrize(
    "verdict,exit_code,color",
    [("PASS", 0, "green"), ("UNKNOWN", 2, "yellow"), ("FAIL", 1, "red")],
)
def test_status_colors(verdict, exit_code, color):
    result = module.make_status(
        {
            "status": verdict,
            "exit_code": exit_code,
            "outcome": "verdict",
            "frame": {"rules": {"rule": ["kind", verdict]}, "violations": []},
        }
    )
    assert result["color"] == color
    assert result[verdict.lower()] == 1
    assert result["exitCode"] == exit_code


def test_diagnostics_without_failed_rules_do_not_change_the_badge():
    validation = {
        "status": "UNKNOWN",
        "exit_code": 2,
        "outcome": "verdict",
        "frame": {"rules": {"rule": ["kind", "PASS"]}, "violations": {}, "gaps": ["gap"]},
    }
    assert module.make_status(validation)["color"] == "green"


def test_missing_frame_is_rejected():
    with pytest.raises(KeyError):
        module.make_status({"outcome": "verdict"})


def test_refusal_is_not_a_verdict():
    with pytest.raises(ValueError, match="did not return a verdict"):
        module.make_status({})


def _declaration_validation(tmp_path: Path, *, applied: bool, gap: bool) -> dict:
    (tmp_path / "architecture-contract.json").write_text(
        json.dumps({"declarations": {"trojan_horse_reach": [{"id": "D-ONE", "module": "pkg.mod", "line": 717}]}}),
        encoding="utf-8",
    )
    findings = []
    if gap:
        findings.append(
            {
                "kind": "trojan_horse_reach.unmatched",
                "subject": (
                    "hygiene:trojan_horse_reach.unmatched:architecture-contract.json"
                    "/declarations/trojan_horse_reach/0:D-ONE"
                ),
                "reason": "matches no trojan horse of the scan: the module has: line 744 scope C.f",
            }
        )
    return {
        "outcome": "verdict",
        "status": "PASS",
        "exit_code": 0,
        "root": str(tmp_path),
        "frame": {
            "rules": {},
            "violations": {},
            "gaps": findings,
            "trojan_horse_reach": [{"id": "D-ONE"}] if applied else [],
        },
    }


def test_declaration_gate_reports_defect_with_id_file_and_line(tmp_path: Path) -> None:
    validation = _declaration_validation(tmp_path, applied=False, gap=True)
    findings = module.declaration_gate_findings(validation)
    assert any(
        "trojan_horse_reach.unmatched" in finding
        and "D-ONE" in finding
        and "pkg/mod.py:717" in finding
        and "scan reports line 744" in finding
        for finding in findings
    ), findings
    assert any("0 applied of 1 declared" in finding for finding in findings), findings


def test_declaration_gate_is_clean_when_every_declaration_applies(tmp_path: Path) -> None:
    validation = _declaration_validation(tmp_path, applied=True, gap=False)
    assert module.declaration_gate_findings(validation) == []
    assert module.declaration_counts(validation) == (1, 1)


def test_declaration_gate_negative_control_exits_non_zero(tmp_path: Path) -> None:
    validation = _declaration_validation(tmp_path, applied=False, gap=True)
    receipt = tmp_path / "validation.json"
    receipt.write_text(json.dumps(validation), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(receipt), "--gate"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "DECLARATION DEFECT: trojan_horse_reach.unmatched D-ONE pkg/mod.py:717" in result.stdout
    assert "DECLARATION DEFECT: declaration count 0 applied of 1 declared" in result.stdout


def test_declaration_gate_positive_control_exits_zero(tmp_path: Path) -> None:
    validation = _declaration_validation(tmp_path, applied=True, gap=False)
    receipt = tmp_path / "validation.json"
    receipt.write_text(json.dumps(validation), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(receipt), "--gate"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
