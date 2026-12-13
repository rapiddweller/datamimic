# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Check an ArchKeel validation receipt against the checked-in architecture budget.

The budget may only go down. A receipt passes when nothing is worse than the budget.
Missing or malformed evidence fails; it is never counted as zero.
"""

import argparse
import json
import os
import subprocess
import sys
from enum import IntEnum
from pathlib import Path
from typing import Any

BUDGET_FILE = "architecture-budget.json"
EXIT_FOR_STATUS = {"PASS": 0, "CONDITIONAL_PASS": 0, "FAIL": 1, "UNKNOWN": 3}
DEFAULT_BASE = "origin/development"


class Status(IntEnum):
    """Verdict statuses, ordered from best to worst."""

    PASS = 0
    CONDITIONAL_PASS = 1
    UNKNOWN = 2
    FAIL = 3


class Counted(IntEnum):
    """What a FAIL rule counts: findings (`frame.details`) or windows (`frame.windows`)."""

    FINDINGS = 0
    WINDOWS = 1


class BudgetError(Exception):
    """The receipt is worse than the budget, or the receipt or budget is unusable."""


def _status(value: object, where: str) -> Status:
    if not isinstance(value, str) or value not in Status.__members__:
        raise BudgetError(f"{where}: unknown status {value!r}")
    return Status[value]


def _counted(entry: dict[str, Any], rule: str) -> Counted:
    value = entry.get("counted")
    if not isinstance(value, str) or value.upper() not in Counted.__members__:
        raise BudgetError(f"budget {rule}: counted must be 'findings' or 'windows', got {value!r}")
    return Counted[value.upper()]


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0


def _verdicts(receipt: dict[str, Any], validate_exit: int | None) -> dict[str, Status]:
    """Validate the receipt and return its rule statuses."""
    try:
        frame = receipt["frame"]
        digests = (frame["contract_digest"], receipt["core"]["code_digest"])
        overall = _status(receipt["status"], "receipt")
        if not (
            receipt["command"] == "validate"
            and receipt["outcome"] == "verdict"
            and type(receipt["exit_code"]) is int
            and receipt["exit_code"] == EXIT_FOR_STATUS[overall.name]
            and (validate_exit is None or receipt["exit_code"] == validate_exit)
            and frame["status"] == receipt["status"]
            and all(isinstance(d, str) and d.strip() for d in digests)
            and isinstance(receipt["rule_verdicts"], list)
            and receipt["rule_verdicts"]
            and isinstance(frame["rules"], dict)
        ):
            raise BudgetError("Incomplete or inconsistent ArchKeel validation receipt")
        rules: dict[str, Status] = {}
        for verdict in receipt["rule_verdicts"]:
            rule = verdict["rule"]
            if not isinstance(rule, str) or rule in rules:
                raise BudgetError(f"Missing or duplicate rule id {rule!r} in rule_verdicts")
            rules[rule] = _status(verdict["status"], rule)
        frame_rules = {rule: _status(row[1], rule) for rule, row in frame["rules"].items()}
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise BudgetError(f"Incomplete ArchKeel validation receipt: {error!r}") from error
    if frame_rules != rules:
        raise BudgetError("rule_verdicts and frame.rules differ in rule ids or statuses")
    if overall != max(rules.values()):
        raise BudgetError(f"Overall status {overall.name} is not the worst rule status {max(rules.values()).name}")
    return rules


def _measured(receipt: dict[str, Any], rule: str, counted: Counted) -> int:
    """Count the evidence of a FAIL rule. Missing or inconsistent evidence fails."""
    frame = receipt["frame"]
    try:
        if counted is Counted.FINDINGS:
            evidence = frame["details"][rule]
            reported = frame["violations"][rule]
        else:
            evidence = frame["windows"][rule]
            reported = next(v["windows"] for v in receipt["rule_verdicts"] if v["rule"] == rule)
    except (KeyError, TypeError, StopIteration) as error:
        raise BudgetError(f"{rule}: {counted.name.lower()} evidence is missing ({error!r})") from error
    if not isinstance(evidence, list) or not evidence:
        raise BudgetError(f"{rule}: {counted.name.lower()} evidence is not a non-empty list")
    if not _is_count(reported) or reported != len(evidence):
        raise BudgetError(f"{rule}: reported count {reported!r} differs from {len(evidence)} listed")
    return len(evidence)


def _check_budget(budget: dict[str, Any]) -> None:
    for rule, entry in budget["rules"].items():
        limit = _status(entry["status"], f"budget {rule}")
        if limit is Status.PASS:
            raise BudgetError(f"budget {rule}: PASS rules have no entry")
        if limit is Status.FAIL:
            _counted(entry, rule)
            if not _is_count(entry.get("max_count")):
                raise BudgetError(f"budget {rule}: a FAIL entry needs an integer max_count >= 0")


def check(
    receipt: dict[str, Any], budget: dict[str, Any], revision: str, validate_exit: int | None = None
) -> list[str]:
    """Return the summary lines. Raise ``BudgetError`` when the receipt is worse than the budget."""
    rules = _verdicts(receipt, validate_exit)
    _check_budget(budget)
    if budget["archkeel_revision"] != revision:
        raise BudgetError(
            f"ArchKeel revision {revision} differs from the budget pin {budget['archkeel_revision']}. "
            "Review the budget, then update the pins."
        )
    if receipt["core"]["code_digest"] != budget["core_code_digest"]:
        raise BudgetError(
            f"ArchKeel core {receipt['core']['code_digest']} differs from the budget pin {budget['core_code_digest']}. "
            "Review the budget, then update the pins."
        )

    allowed = budget["rules"]
    errors = [f"{rule}: budgeted rule is missing from the receipt" for rule in sorted(set(allowed) - set(rules))]
    notes: list[str] = []
    for rule, actual in rules.items():
        entry = allowed.get(rule)
        if entry is None:
            if actual is not Status.PASS:
                errors.append(f"{rule}: {actual.name} is not in the budget")
            continue
        limit = _status(entry["status"], f"budget {rule}")
        if actual > limit:
            errors.append(f"{rule}: {actual.name} is worse than the budgeted {limit.name}")
        elif limit is Status.FAIL and actual is Status.UNKNOWN and entry.get("allow_unknown") is not True:
            errors.append(f"{rule}: counted rule is UNKNOWN, its evidence is lost (budget needs allow_unknown)")
        elif actual is Status.FAIL:
            counted = _counted(entry, rule)
            count = _measured(receipt, rule, counted)
            if count > entry["max_count"]:
                errors.append(f"{rule}: {count} {counted.name.lower()} exceed the budget of {entry['max_count']}")
            elif count < entry["max_count"]:
                notes.append(f"{rule}: {count} {counted.name.lower()} is below the budget. Lower max_count to {count}.")
        elif actual < limit:
            notes.append(f"{rule}: now {actual.name}. Lower the budget status or remove the entry.")
    if errors:
        raise BudgetError("\n".join(errors))
    return [f"Architecture budget kept: receipt status {receipt['status']}.", *notes]


def check_not_raised(budget: dict[str, Any], base: dict[str, Any]) -> list[str]:
    """Return the errors for every allowance that is larger than in the base budget and has no owner_approval."""
    errors: list[str] = []
    for rule, entry in budget["rules"].items():
        old = base["rules"].get(rule)
        approved = isinstance(entry.get("owner_approval"), str) and entry["owner_approval"].strip()
        if old is None:
            raised = "is a new allowed rule"
        elif _status(entry["status"], rule) > _status(old["status"], rule):
            raised = f"has a weaker status than {old['status']}"
        elif entry.get("max_count", 0) > old.get("max_count", 0):
            raised = f"has a higher max_count than {old.get('max_count')}"
        elif entry.get("allow_unknown") is True and old.get("allow_unknown") is not True:
            raised = "newly allows UNKNOWN"
        else:
            continue
        if not approved:
            errors.append(f"{rule}: allowance {raised} and has no owner_approval reason")
    return errors


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=False)


def base_budget() -> dict[str, Any] | None:
    """Read the budget of the base branch. Return None when there is no base to compare with."""
    in_ci = bool(os.environ.get("GITHUB_BASE_REF"))
    ref = f"origin/{os.environ['GITHUB_BASE_REF']}" if in_ci else DEFAULT_BASE
    if _git("rev-parse", "--verify", "--quiet", ref).returncode != 0:
        if in_ci:
            raise BudgetError(f"Base ref {ref} is not available")
        return None
    point = _git("merge-base", "HEAD", ref).stdout.strip() if not in_ci else ref
    if not point or _git("cat-file", "-e", f"{point}:{BUDGET_FILE}").returncode != 0:
        return None  # the base has no budget yet
    shown = _git("show", f"{point}:{BUDGET_FILE}")
    if shown.returncode != 0:
        raise BudgetError(f"Cannot read the base budget: {shown.stderr.strip()}")
    loaded = json.loads(shown.stdout)
    if not isinstance(loaded, dict):
        raise BudgetError("The base budget must be a JSON object")
    return loaded


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("budget", type=Path)
    parser.add_argument("--revision", required=True, help="the ArchKeel revision of the Makefile")
    parser.add_argument("--validate-exit", type=int, help="exit code of the ArchKeel validate command")
    parser.add_argument("--no-base", action="store_true", help="skip the comparison with the base budget (tests)")
    args = parser.parse_args(argv)
    try:
        receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
        budget = json.loads(args.budget.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict) or not isinstance(budget, dict):
            raise BudgetError("Receipt and budget must be JSON objects")
        lines = check(receipt, budget, args.revision, args.validate_exit)
        base = None if args.no_base else base_budget()
        if base is not None:
            raised = check_not_raised(budget, base)
            if raised:
                raise BudgetError("\n".join(raised))
    except (OSError, ValueError, KeyError) as error:
        print(f"Architecture budget check failed: {error!r}", file=sys.stderr)
        return 1
    except BudgetError as error:
        print(f"Architecture budget check failed:\n{error}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
