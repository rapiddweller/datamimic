# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Write architecture contracts in one canonical JSON layout, or check them."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACT_NAME = "architecture-contract.json"


def contract_paths(root: Path) -> list[Path]:
    """Return the root contract first, then every mounted contract in a stable order."""
    paths: list[Path] = []
    entry = root / CONTRACT_NAME
    if entry.is_file():
        paths.append(entry)
    paths.extend(sorted((root / "docs/architecture/inner").rglob(CONTRACT_NAME)))
    if not paths:
        raise SystemExit(f"no {CONTRACT_NAME} files found below {root}")
    return paths


def canonical_text(path: Path) -> str:
    """Preserve declaration order; only fix indentation, separators, Unicode and the final newline."""
    document = json.loads(path.read_text(encoding="utf-8"))
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository containing the contracts")
    parser.add_argument("--check", action="store_true", help="report drift without writing files")
    args = parser.parse_args(argv)

    drift: list[str] = []
    for path in contract_paths(args.root):
        current = path.read_text(encoding="utf-8")
        canonical = canonical_text(path)
        if current == canonical:
            continue
        if args.check:
            drift.append(path.relative_to(args.root).as_posix())
        else:
            path.write_text(canonical, encoding="utf-8")

    if drift:
        print("non-canonical contracts: " + ", ".join(drift), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
