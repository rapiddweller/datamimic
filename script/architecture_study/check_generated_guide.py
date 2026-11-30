# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Compare a checked-in architecture guide with a freshly generated one."""

from __future__ import annotations

import argparse
import difflib
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("expected", type=Path, help="checked-in generated guide")
    parser.add_argument("generated", type=Path, help="freshly generated guide")
    args = parser.parse_args(argv)

    expected = args.expected.read_text(encoding="utf-8").splitlines()
    generated = args.generated.read_text(encoding="utf-8").splitlines()
    if expected == generated:
        return 0

    diff = difflib.unified_diff(
        expected,
        generated,
        fromfile=args.expected.as_posix(),
        tofile=args.generated.as_posix(),
        lineterm="",
    )
    print("architecture guide is out of date; regenerate it with `make architecture-guide`:", file=sys.stderr)
    for line in list(diff)[:80]:
        print(line, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
