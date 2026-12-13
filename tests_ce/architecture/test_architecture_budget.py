# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""The architecture budget fails every regression and passes the current state."""

import copy
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location(
    "check_architecture_budget", ROOT / "script/check_architecture_budget.py"
)
assert _SPEC is not None and _SPEC.loader is not None
budget_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(budget_check)

DIGEST = "a" * 64
FAIL_RULE = "PYTHON-DEFAULT/datamimic_ce/string_literal_compare"
UNKNOWN_RULE = "CE-REQUIRES"

BUDGET: dict[str, Any] = {
    "archkeel_revision": "rev",
    "core_code_digest": DIGEST,
    "rules": {
        UNKNOWN_RULE: {"status": "UNKNOWN", "reason": "r"},
        FAIL_RULE: {"status": "FAIL", "counted": "details", "max_count": 2, "reason": "r"},
    },
}


def receipt(verdicts: dict[str, str], details: int = 2, exit_code: int = 1) -> dict[str, Any]:
    return {
        "command": "validate",
        "outcome": "verdict",
        "exit_code": exit_code,
        "status": "FAIL",
        "core": {"code_digest": DIGEST},
        "frame": {
            "status": "FAIL",
            "contract_digest": "c",
            "details": {FAIL_RULE: [{}] * details},
            "windows": {},
        },
        "rule_verdicts": [{"rule": rule, "status": status} for rule, status in verdicts.items()],
    }


CURRENT = {"A-RULE": "PASS", UNKNOWN_RULE: "UNKNOWN", FAIL_RULE: "FAIL"}


def test_current_state_passes() -> None:
    lines = budget_check.check(receipt(CURRENT), BUDGET, 1)
    assert lines == ["Architecture budget kept: receipt status FAIL."]


def test_all_pass_receipt_passes() -> None:
    assert budget_check.check(receipt({"A-RULE": "PASS"}), BUDGET)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda r: r["rule_verdicts"].append({"rule": "NEW", "status": "FAIL"}), "NEW: FAIL is not in the budget"),
        (
            lambda r: r["rule_verdicts"].append({"rule": "NEW", "status": "UNKNOWN"}),
            "NEW: UNKNOWN is not in the budget",
        ),
        (
            lambda r: r["rule_verdicts"][1].update(status="FAIL"),
            f"{UNKNOWN_RULE}: FAIL is worse than the budgeted UNKNOWN",
        ),
        (lambda r: r["frame"]["details"].update({FAIL_RULE: [{}] * 3}), "3 details exceed the budget of 2"),
        (lambda r: r["core"].update(code_digest="b" * 64), "differs from the budget pin"),
        (lambda r: r["frame"].update(contract_digest=""), "Incomplete or inconsistent"),
        (lambda r: r["core"].pop("code_digest"), "Incomplete"),
        (lambda r: r.update(rule_verdicts=[]), "Incomplete or inconsistent"),
        (lambda r: r.update(exit_code=2), "Incomplete or inconsistent"),
    ],
)
def test_regression_fails(mutate: Any, message: str) -> None:
    bad = receipt(CURRENT)
    mutate(bad)
    with pytest.raises(budget_check.BudgetError, match=message):
        budget_check.check(bad, BUDGET, None)


def test_validate_exit_must_match_receipt() -> None:
    with pytest.raises(budget_check.BudgetError):
        budget_check.check(receipt(CURRENT), BUDGET, 2)


def test_count_below_budget_passes_with_lower_message() -> None:
    lines = budget_check.check(receipt(CURRENT, details=1), BUDGET, 1)
    assert any("Lower max_count to 1" in line for line in lines)


def test_main_reports_missing_receipt(tmp_path: Path) -> None:
    budget_file = tmp_path / "budget.json"
    budget_file.write_text(json.dumps(copy.deepcopy(BUDGET)))
    assert budget_check.main([str(tmp_path / "missing.json"), str(budget_file)]) == 1


def test_checked_in_budget_names_only_non_pass_rules() -> None:
    budget = json.loads((ROOT / "architecture-budget.json").read_text(encoding="utf-8"))
    for rule, entry in budget["rules"].items():
        assert entry["status"] != "PASS", rule
        assert entry["reason"].strip(), rule
