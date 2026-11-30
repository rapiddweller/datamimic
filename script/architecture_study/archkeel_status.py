# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Report the native ArchKeel rule verdicts in CI and on GitHub Pages."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

REPORT_URL = "https://rapiddweller.github.io/datamimic/"
DECLARATION_MARKER = "/declarations/"
_DECLARATION_SITE = re.compile(r"/declarations/[^/]+/(?P<index>\d+)(?::(?P<id>[^:]+))?$")
_SCANNED_LINE = re.compile(r"line (\d+)")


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
    declared, applied = declaration_counts(validation)
    message = f"{counts['PASS']} pass · {counts['UNKNOWN']} unknown · {counts['FAIL']} fail"
    if declared or applied:
        message += f" · {applied}/{declared} declarations applied"
    return {
        "schemaVersion": 1,
        "label": "ArchKeel",
        "message": message,
        "color": "red" if counts["FAIL"] else "yellow" if counts["UNKNOWN"] else "green",
        "status": status,
        "exitCode": exit_code,
        "pass": counts["PASS"],
        "unknown": counts["UNKNOWN"],
        "fail": counts["FAIL"],
        "violations": len(violations),
        "declaredDeclarations": declared,
        "appliedDeclarations": applied,
        "reportUrl": REPORT_URL,
    }


def _declared_trojan_horses(validation: dict) -> tuple[list, Path | None]:
    """Read the root contract named by the validation receipt, when the receipt names a root."""
    root_value = validation.get("root")
    if not root_value:
        return [], None
    path = Path(root_value) / "architecture-contract.json"
    if not path.is_file():
        return [], path
    document = json.loads(path.read_text(encoding="utf-8"))
    declarations = document.get("declarations", {})
    listed = declarations.get("trojan_horse_reach", [])
    return listed if isinstance(listed, list) else [], path


def declaration_counts(validation: dict) -> tuple[int, int]:
    """Compare declared reach declarations with the applications in the frame."""
    declared, _ = _declared_trojan_horses(validation)
    applied = validation["frame"].get("trojan_horse_reach", [])
    return len(declared), len(applied if isinstance(applied, list) else [])


def _declaration_location(subject: str, reason: str, declared_by_id: dict) -> tuple[str, str]:
    """Turn a declaration gap subject into an id and a source location for a maintainer."""
    match = _DECLARATION_SITE.search(subject)
    identifier = match.group("id") if match and match.group("id") else subject.rsplit(":", 1)[-1]
    declaration = declared_by_id.get(identifier, {})
    module = declaration.get("module", "")
    source = module.replace(".", "/") + ".py" if module else "architecture-contract.json"
    line = declaration.get("line", "?")
    location = f"{source}:{line}"
    scanned = _SCANNED_LINE.search(reason)
    if scanned:
        location += f" (scan reports line {scanned.group(1)})"
    return identifier, location


def declaration_gate_findings(validation: dict) -> list[str]:
    """Report every unapplied declaration and the applied-versus-declared count mismatch."""
    frame = validation["frame"]
    declared, contract_path = _declared_trojan_horses(validation)
    declared_by_id = {item.get("id"): item for item in declared if isinstance(item, dict)}
    applied = frame.get("trojan_horse_reach", [])
    applied = applied if isinstance(applied, list) else []

    findings: list[str] = []
    for gap in frame.get("gaps", []):
        if not isinstance(gap, dict):
            continue
        subject = str(gap.get("subject", ""))
        if DECLARATION_MARKER not in subject:
            continue
        reason = str(gap.get("reason", "")).replace("\n", " ").strip()
        identifier, location = _declaration_location(subject, reason, declared_by_id)
        detail = reason if len(reason) <= 240 else reason[:237] + "..."
        findings.append(f"{gap.get('kind', 'declaration defect')} {identifier} {location}: {detail}")

    contract = contract_path.as_posix() if contract_path else "architecture-contract.json"
    if len(applied) != len(declared):
        findings.append(f"declaration count {len(applied)} applied of {len(declared)} declared in {contract}")
    return findings


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("validation", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output", type=Path)
    mode.add_argument("--gate", action="store_true")
    args = parser.parse_args()
    try:
        validation = json.loads(args.validation.read_text(encoding="utf-8"))
        result = make_status(validation)
        defects = declaration_gate_findings(validation)
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"Invalid ArchKeel validation ({args.validation}): {error}") from error
    if args.gate:
        print(f"ArchKeel: {result['message']}; diagnostics: {args.validation}")
        for name, (_, verdict) in validation["frame"]["rules"].items():
            if verdict == "FAIL":
                print(f"FAIL: {name}")
        for defect in defects:
            print(f"DECLARATION DEFECT: {defect}")
        raise SystemExit(1 if result["fail"] or defects else 0)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
