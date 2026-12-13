# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The 4.3 to 5.0 import table must name modules and objects that exist."""

import importlib
import re
from pathlib import Path

import pytest

_PAGE = Path(__file__).parents[3] / "docs" / "migrations" / "imports-4.3-to-5.0.md"
_SECTION_START = "## Complete path table"
_SECTION_END = "## Removed without a direct replacement"
_ROW = re.compile(r"^\| `(datamimic_ce[\w.]*)` \| `(datamimic_ce[\w.]*)` \| (.+) \|$")
_HEADER = ("| 4.3 module | 5.0 module | Names |", "|---|---|---|")

Row = tuple[str, str, list[str]]


def parse_rows(text: str) -> list[Row]:
    """Return the data rows of the complete table; fail on any table line of another shape."""
    start = text.index(_SECTION_START)
    section = text[start : text.index(_SECTION_END, start)]
    rows: list[Row] = []
    for line in section.splitlines():
        if not line.startswith("|") or line in _HEADER:
            continue
        match = _ROW.match(line)
        if match is None:
            raise AssertionError(f"Malformed table row: {line!r}")
        names = [] if match.group(3) == "all constants" else re.findall(r"`(\w+)`", match.group(3))
        # A names cell that holds text but no backticked name would otherwise skip the object check.
        if match.group(3) != "all constants" and not names:
            raise AssertionError(f"No object names in row: {line!r}")
        rows.append((match.group(1), match.group(2), names))
    if not rows:
        raise AssertionError("The complete path table has no rows.")
    return rows


def old_path_is_gone(old: str) -> bool:
    """True when the old module fails to import because it or one of its parents is absent."""
    try:
        importlib.import_module(old)
    except ModuleNotFoundError as error:
        parts = old.split(".")
        parents = {".".join(parts[:i]) for i in range(1, len(parts) + 1)}
        # Another missing module means the legacy code exists and is broken, not gone.
        return error.name in parents
    return False


_ROWS = parse_rows(_PAGE.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("old", "new", "names"), _ROWS, ids=[f"{old}->{new}" for old, new, _ in _ROWS])
def test_new_path_holds_each_named_object(old: str, new: str, names: list[str]) -> None:
    module = importlib.import_module(new)
    missing = [name for name in names if not hasattr(module, name)]
    assert not missing, f"{new} lacks {missing} (4.3 path {old})"


def test_old_paths_are_gone() -> None:
    still_there = sorted({old for old, _new, _names in _ROWS if not old_path_is_gone(old)})
    assert not still_there
