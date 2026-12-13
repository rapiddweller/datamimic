# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Check an ArchKeel validation receipt against the checked-in architecture budget.

The budget may only go down. A receipt passes when nothing is worse than the budget.
"""

import argparse
import json
import sys
from enum import IntEnum
from pathlib import Path
from typing import Any

RECEIPT_EXIT_CODES = (0, 1, 3)


class Status(IntEnum):
    """Verdict statuses, ordered from best to worst."""

    PASS = 0
    CONDITIONAL_PASS = 1
    UNKNOWN = 2
    FAIL = 3


class BudgetError(Exception):
    """The receipt is worse than the budget, or the receipt or budget is unusable."""


def _status(value: object, where: str) -> Status:
    if not isinstance(value, str) or value not in Status.__members__:
        raise BudgetError(f"{where}: unknown status {value!r}")
    return Status[value]


def _check_receipt(receipt: dict[str, Any], validate_exit: int | None) -> None:
    try:
        frame = receipt["frame"]
        digests = (frame["contract_digest"], receipt["core"]["code_digest"])
        ok = (
            receipt["command"] == "validate"
            and receipt["outcome"] == "verdict"
            and type(receipt["exit_code"]) is int
            and receipt["exit_code"] in RECEIPT_EXIT_CODES
            and (validate_exit is None or receipt["exit_code"] == validate_exit)
            and frame["status"] == receipt["status"]
            and all(isinstance(d, str) and d.strip() for d in digests)
            and isinstance(receipt["rule_verdicts"], list)
            and bool(receipt["rule_verdicts"])
        )
    except (KeyError, TypeError) as error:
        raise BudgetError(f"Incomplete ArchKeel validation receipt: {error!r}") from error
    if not ok:
        raise BudgetError("Incomplete or inconsistent ArchKeel validation receipt")


def _count(receipt: dict[str, Any], rule: str, counted: str) -> int:
    if counted not in ("details", "windows"):
        raise BudgetError(f"{rule}: counted must be 'details' or 'windows', got {counted!r}")
    entries = receipt["frame"][counted].get(rule)
    return len(entries) if isinstance(entries, list) else 0


def check(receipt: dict[str, Any], budget: dict[str, Any], validate_exit: int | None = None) -> list[str]:
    """Return the summary lines. Raise ``BudgetError`` when the receipt is worse than the budget."""
    _check_receipt(receipt, validate_exit)
    pinned = budget["core_code_digest"]
    if receipt["core"]["code_digest"] != pinned:
        raise BudgetError(
            f"ArchKeel core {receipt['core']['code_digest']} differs from the budget pin {pinned} "
            f"(revision {budget['archkeel_revision']}). Review the budget, then update both pins."
        )

    allowed = budget["rules"]
    errors: list[str] = []
    notes: list[str] = []
    seen: set[str] = set()
    for verdict in receipt["rule_verdicts"]:
        rule = verdict["rule"]
        seen.add(rule)
        actual = _status(verdict["status"], rule)
        entry = allowed.get(rule)
        if entry is None:
            if actual > Status.CONDITIONAL_PASS:
                errors.append(f"{rule}: {actual.name} is not in the budget")
            continue
        limit = _status(entry["status"], f"budget {rule}")
        if actual > limit:
            errors.append(f"{rule}: {actual.name} is worse than the budgeted {limit.name}")
            continue
        if "max_count" not in entry:
            if actual < limit:
                notes.append(f"{rule}: now {actual.name}. Lower the budget status to {actual.name}.")
            continue
        count = _count(receipt, rule, entry["counted"])
        maximum = entry["max_count"]
        if actual == Status.FAIL and count > maximum:
            errors.append(f"{rule}: {count} {entry['counted']} exceed the budget of {maximum}")
        elif count < maximum:
            notes.append(
                f"{rule}: {count} {entry['counted']} is below the budget of {maximum}. Lower max_count to {count}."
            )
    for rule in sorted(set(allowed) - seen):
        notes.append(f"{rule}: not in the receipt. Remove the budget entry.")

    if errors:
        raise BudgetError("\n".join(errors))
    return [f"Architecture budget kept: receipt status {receipt['status']}.", *notes]


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("budget", type=Path)
    parser.add_argument("--validate-exit", type=int, help="exit code of the ArchKeel validate command")
    args = parser.parse_args(argv)
    try:
        receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
        budget = json.loads(args.budget.read_text(encoding="utf-8"))
        if not isinstance(receipt, dict) or not isinstance(budget, dict):
            raise BudgetError("Receipt and budget must be JSON objects")
        lines = check(receipt, budget, args.validate_exit)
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
