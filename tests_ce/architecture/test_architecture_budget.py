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
REVISION = "rev"
FAIL_RULE = "FINDINGS-RULE"
WINDOW_RULE = "WINDOWS-RULE"
UNKNOWN_RULE = "UNKNOWN-RULE"
CP_RULE = "CP-RULE"

BUDGET: dict[str, Any] = {
    "archkeel_revision": REVISION,
    "core_code_digest": DIGEST,
    "rules": {
        UNKNOWN_RULE: {"status": "UNKNOWN", "reason": "r"},
        CP_RULE: {"status": "CONDITIONAL_PASS", "reason": "r"},
        FAIL_RULE: {"status": "FAIL", "counted": "findings", "max_count": 2, "reason": "r"},
        WINDOW_RULE: {"status": "FAIL", "counted": "windows", "max_count": 3, "reason": "r"},
    },
}
CURRENT = {
    "A-RULE": "PASS",
    UNKNOWN_RULE: "UNKNOWN",
    CP_RULE: "CONDITIONAL_PASS",
    FAIL_RULE: "FAIL",
    WINDOW_RULE: "FAIL",
}
EXIT_FOR = {"PASS": 0, "CONDITIONAL_PASS": 0, "FAIL": 1, "UNKNOWN": 3}


def receipt(verdicts: dict[str, str] | None = None, findings: int = 2, windows: int = 3) -> dict[str, Any]:
    verdicts = CURRENT if verdicts is None else verdicts
    overall = max(verdicts.values(), key=["PASS", "CONDITIONAL_PASS", "UNKNOWN", "FAIL"].index)
    return {
        "command": "validate",
        "outcome": "verdict",
        "exit_code": EXIT_FOR[overall],
        "status": overall,
        "core": {"code_digest": DIGEST},
        "frame": {
            "status": overall,
            "contract_digest": "c",
            "rules": {rule: ["kind", status] for rule, status in verdicts.items()},
            "details": {FAIL_RULE: [{}] * findings},
            "violations": {FAIL_RULE: findings},
            "windows": {WINDOW_RULE: [{}] * windows},
        },
        "rule_verdicts": [
            {"rule": rule, "status": status, "windows": windows if rule == WINDOW_RULE else 0}
            for rule, status in verdicts.items()
        ],
    }


def run(bad: dict[str, Any], budget: dict[str, Any] | None = None, code: int | None = None) -> list[str]:
    return budget_check.check(bad, BUDGET if budget is None else budget, REVISION, code)


def test_current_state_passes() -> None:
    assert run(receipt(), code=1) == ["Architecture budget kept: receipt status FAIL."]


def test_all_pass_receipt_passes_and_asks_to_lower_the_budget() -> None:
    lines = run(receipt({rule: "PASS" for rule in CURRENT}, windows=0))
    assert len([line for line in lines if "Lower the budget status or remove the entry" in line]) == 4


def test_count_below_budget_passes_with_lower_message() -> None:
    lines = run(receipt(findings=1, windows=2), code=1)
    assert any("Lower max_count to 1" in line for line in lines)
    assert any("Lower max_count to 2" in line for line in lines)


def mutate_verdict(rule: str, status: str) -> Any:
    def apply(r: dict[str, Any]) -> None:
        next(v for v in r["rule_verdicts"] if v["rule"] == rule)["status"] = status
        r["frame"]["rules"][rule][1] = status

    return apply


@pytest.mark.parametrize(
    "mutate, message",
    [
        # new rules
        (
            lambda r: r["rule_verdicts"].append({"rule": "NEW", "status": "FAIL"}),
            "rule_verdicts and frame.rules differ",
        ),
        (mutate_verdict("A-RULE", "UNKNOWN"), "A-RULE: UNKNOWN is not in the budget"),
        (mutate_verdict("A-RULE", "CONDITIONAL_PASS"), "A-RULE: CONDITIONAL_PASS is not in the budget"),
        # status regressions
        (mutate_verdict(UNKNOWN_RULE, "FAIL"), f"{UNKNOWN_RULE}: FAIL is worse than the budgeted UNKNOWN"),
        (mutate_verdict(CP_RULE, "UNKNOWN"), f"{CP_RULE}: UNKNOWN is worse"),
        # counts
        (
            lambda r: (
                r["frame"]["details"].update({FAIL_RULE: [{}] * 3}) or r["frame"]["violations"].update({FAIL_RULE: 3})
            ),
            "3 findings exceed",
        ),
        (
            lambda r: r["frame"]["windows"].update({WINDOW_RULE: [{}] * 4}) or r["rule_verdicts"][-1].update(windows=4),
            "4 windows exceed",
        ),
        # missing or malformed evidence is never zero
        (lambda r: r["frame"]["details"].pop(FAIL_RULE), "findings evidence is missing"),
        (lambda r: r["frame"]["details"].update({FAIL_RULE: "x"}), "not a non-empty list"),
        (lambda r: r["frame"]["details"].update({FAIL_RULE: []}), "not a non-empty list"),
        (lambda r: r["frame"]["violations"].update({FAIL_RULE: 1}), "reported count 1 differs from 2 listed"),
        (lambda r: r["frame"]["windows"].pop(WINDOW_RULE), "windows evidence is missing"),
        (lambda r: r["rule_verdicts"][-1].update(windows=1), "reported count 1 differs from 3 listed"),
        # missing, renamed, duplicate and inconsistent rules
        (
            lambda r: (r["rule_verdicts"].pop(1), r["frame"]["rules"].pop(UNKNOWN_RULE)),
            f"{UNKNOWN_RULE}: budgeted rule is missing",
        ),
        (lambda r: r["rule_verdicts"].append(dict(r["rule_verdicts"][0])), "duplicate rule id"),
        (lambda r: r["frame"]["rules"][FAIL_RULE].__setitem__(1, "UNKNOWN"), "differ in rule ids or statuses"),
        # overall status
        (
            lambda r: r.update(status="UNKNOWN") or r["frame"].update(status="UNKNOWN") or r.update(exit_code=3),
            "not the worst rule status",
        ),
        (
            lambda r: r.update(status="PASS") or r["frame"].update(status="PASS") or r.update(exit_code=0),
            "not the worst rule status",
        ),
        (lambda r: r.update(exit_code=3), "Incomplete or inconsistent"),
        # receipt integrity and pins
        (lambda r: r["core"].update(code_digest="b" * 64), "differs from the budget pin"),
        (lambda r: r["frame"].update(contract_digest=""), "Incomplete or inconsistent"),
        (lambda r: r["core"].pop("code_digest"), "Incomplete"),
        (lambda r: r.update(rule_verdicts=[]), "Incomplete or inconsistent"),
        (lambda r: r.update(exit_code=2), "Incomplete or inconsistent"),
    ],
)
def test_regression_fails(mutate: Any, message: str) -> None:
    bad = receipt()
    mutate(bad)
    with pytest.raises(budget_check.BudgetError, match=message):
        run(bad)


def test_counted_fail_rule_turning_unknown_fails_unless_allowed() -> None:
    unknown = receipt({**CURRENT, FAIL_RULE: "UNKNOWN"})
    with pytest.raises(budget_check.BudgetError, match="its evidence is lost"):
        run(unknown)
    allowed = copy.deepcopy(BUDGET)
    allowed["rules"][FAIL_RULE]["allow_unknown"] = True
    assert run(unknown, allowed)


def test_revision_mismatch_fails() -> None:
    with pytest.raises(budget_check.BudgetError, match="revision other differs"):
        budget_check.check(receipt(), BUDGET, "other")


def test_validate_exit_must_match_receipt() -> None:
    with pytest.raises(budget_check.BudgetError):
        run(receipt(), code=2)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda b: b["rules"][FAIL_RULE].pop("max_count"), "integer max_count"),
        (lambda b: b["rules"][FAIL_RULE].update(max_count=-1), "integer max_count"),
        (lambda b: b["rules"][FAIL_RULE].update(max_count=True), "integer max_count"),
        (lambda b: b["rules"][FAIL_RULE].update(counted="lines"), "counted must be"),
        (lambda b: b["rules"][CP_RULE].update(status="PASS"), "PASS rules have no entry"),
    ],
)
def test_invalid_budget_fails(mutate: Any, message: str) -> None:
    budget = copy.deepcopy(BUDGET)
    mutate(budget)
    with pytest.raises(budget_check.BudgetError, match=message):
        run(receipt(), budget)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda b: b["rules"][FAIL_RULE].update(max_count=3), "higher max_count than 2"),
        (lambda b: b["rules"][UNKNOWN_RULE].update(status="FAIL"), "weaker status than UNKNOWN"),
        (lambda b: b["rules"].update({"NEW": {"status": "UNKNOWN", "reason": "r"}}), "new allowed rule"),
        (lambda b: b["rules"][FAIL_RULE].update(allow_unknown=True), "newly allows UNKNOWN"),
    ],
)
def test_raising_the_budget_needs_owner_approval(mutate: Any, message: str) -> None:
    raised = copy.deepcopy(BUDGET)
    mutate(raised)
    errors = budget_check.check_not_raised(raised, BUDGET)
    assert len(errors) == 1 and message in errors[0]
    for rule in raised["rules"]:
        raised["rules"][rule]["owner_approval"] = "Owner approved in the PR review."
    assert budget_check.check_not_raised(raised, BUDGET) == []


def test_lowering_or_keeping_the_budget_needs_no_approval() -> None:
    lowered = copy.deepcopy(BUDGET)
    lowered["rules"][FAIL_RULE]["max_count"] = 1
    del lowered["rules"][CP_RULE]
    assert budget_check.check_not_raised(lowered, BUDGET) == []
    assert budget_check.check_not_raised(BUDGET, BUDGET) == []


def test_main_reports_missing_receipt(tmp_path: Path) -> None:
    budget_file = tmp_path / "budget.json"
    budget_file.write_text(json.dumps(BUDGET))
    assert (
        budget_check.main([str(tmp_path / "missing.json"), str(budget_file), "--revision", REVISION, "--no-base"]) == 1
    )


def test_checked_in_budget_names_only_non_pass_rules() -> None:
    budget = json.loads((ROOT / "architecture-budget.json").read_text(encoding="utf-8"))
    for rule, entry in budget["rules"].items():
        assert entry["status"] != "PASS", rule
        assert entry["reason"].strip(), rule
