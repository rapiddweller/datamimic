# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Naming gate for site and premise declaration IDs in every CE contract."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]

ID_PATTERN = re.compile(r"^CE-[A-Z0-9]+(?:-[A-Z0-9]+)+$")
PROVENANCE_TOKEN_PATTERN = re.compile(r"-(?:LA|MV)-\d+(?:-|$)")

# These declaration namespaces define their own identifiers; they do not name an
# observed site or a contract premise. See docs/architecture/inner/target.md.
NON_SITE_DECLARATIONS = frozenset({"public_commands", "paths", "spot_owners", "uml"})


def _contract_files() -> tuple[Path, ...]:
    return (
        ROOT / "architecture-contract.json",
        *sorted((ROOT / "docs/architecture/inner").rglob("architecture-contract.json")),
    )


def _walk_ids(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        value = node.get("id")
        if isinstance(value, str):
            yield value
        for key, child in node.items():
            if key != "id":
                yield from _walk_ids(child)
    elif isinstance(node, list):
        for child in node:
            yield from _walk_ids(child)


def _declaration_ids(payload: dict[str, Any]) -> list[tuple[str, str]]:
    declarations = payload.get("declarations", {})
    return [
        (section, declaration_id)
        for section, value in sorted(declarations.items())
        if section not in NON_SITE_DECLARATIONS
        for declaration_id in _walk_ids(value)
    ]


def _id_violations(declaration_id: str) -> list[str]:
    violations: list[str] = []
    if not ID_PATTERN.fullmatch(declaration_id):
        violations.append("does not match ^CE-[A-Z0-9]+(-[A-Z0-9]+)+$")
    if declaration_id.rsplit("-", 1)[-1].isdigit():
        violations.append("has a trailing numeric segment; position and order are not part of the ID")
    match = PROVENANCE_TOKEN_PATTERN.search(declaration_id)
    if match is not None:
        violations.append(f"carries provenance token {match.group(0)}; put it in `provenance`")
    return violations


def test_all_contract_declaration_ids_follow_the_naming_rule() -> None:
    seen: dict[str, str] = {}
    failures: list[str] = []
    total = 0

    for path in _contract_files():
        payload = json.loads(path.read_text(encoding="utf-8"))
        for section, declaration_id in _declaration_ids(payload):
            total += 1
            location = f"{path.relative_to(ROOT).as_posix()}:declarations.{section}:{declaration_id}"
            if declaration_id in seen:
                failures.append(f"duplicate ID {declaration_id} at {location} and {seen[declaration_id]}")
            else:
                seen[declaration_id] = location
            for violation in _id_violations(declaration_id):
                failures.append(f"{location} {violation}")

    assert total, "no declaration IDs found; the naming gate must not pass vacuously"
    assert not failures, "\n".join(failures)


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("CE-FOO-1", "trailing numeric segment"),
        ("CE-LA-035", "provenance token"),
    ],
)
def test_negative_control(candidate: str, expected: str) -> None:
    """The gate rejects an ordinal ID and a lane code used as an ID."""

    violations = _id_violations(candidate)
    assert any(expected in violation for violation in violations), violations
