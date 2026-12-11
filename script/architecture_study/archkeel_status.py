# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Report the native ArchKeel rule verdicts in CI and on GitHub Pages."""

import argparse
import json
from collections import Counter
from pathlib import Path

REPORT_URL = "https://rapiddweller.github.io/datamimic/"


def make_status(validation: dict) -> dict:
    if not isinstance(validation, dict) or validation.get("outcome") != "verdict":
        raise ValueError("ArchKeel did not return a verdict")
    frame = validation["frame"]
    rules = frame["rules"]
    violations = frame["violations"]
    if not isinstance(rules, dict) or not isinstance(violations, (dict, list)):
        raise ValueError("Invalid ArchKeel frame")
    counts = Counter()
    for rule in rules.values():
        if not isinstance(rule, list) or len(rule) != 2 or rule[1] not in ("PASS", "UNKNOWN", "FAIL"):
            raise ValueError("Invalid ArchKeel rule")
        counts[rule[1]] += 1
    status = validation["status"]
    exit_code = validation["exit_code"]
    if {"PASS": 0, "UNKNOWN": 2, "FAIL": 1}.get(status) != exit_code:
        raise ValueError("Invalid ArchKeel verdict")
    message = f"{status} · {counts['PASS']} pass · {counts['UNKNOWN']} unknown · {counts['FAIL']} fail"
    return {
        "schemaVersion": 1,
        "label": "ArchKeel",
        "message": message,
        "color": "red" if status == "FAIL" else "yellow" if status == "UNKNOWN" else "green",
        "status": status,
        "exitCode": exit_code,
        "pass": counts["PASS"],
        "unknown": counts["UNKNOWN"],
        "fail": counts["FAIL"],
        "violations": len(violations),
        "reportUrl": REPORT_URL,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("validation", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        validation = json.loads(args.validation.read_text(encoding="utf-8"))
        result = make_status(validation)
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"Invalid ArchKeel validation ({args.validation}): {error}") from error
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
