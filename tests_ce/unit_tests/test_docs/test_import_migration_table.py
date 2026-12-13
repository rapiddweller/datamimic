# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The 4.3 to 5.0 import table must name modules and objects that exist."""

import importlib
import re
from pathlib import Path

import pytest

_PAGE = Path(__file__).parents[3] / "docs" / "migrations" / "imports-4.3-to-5.0.md"
_ROW = re.compile(r"^\| `(datamimic_ce[\w.]*)` \| `(datamimic_ce[\w.]*)` \| (.+) \|$")


def _rows() -> list[tuple[str, str, list[str]]]:
    rows = []
    for line in _PAGE.read_text(encoding="utf-8").splitlines():
        match = _ROW.match(line)
        if match is None:
            continue
        names = re.findall(r"`(\w+)`", match.group(3))
        rows.append((match.group(1), match.group(2), names))
    return rows


def test_table_has_rows() -> None:
    assert len(_rows()) > 150


@pytest.mark.parametrize(("old", "new", "names"), _rows(), ids=lambda value: value if isinstance(value, str) else "")
def test_new_path_holds_each_named_object(old: str, new: str, names: list[str]) -> None:
    module = importlib.import_module(new)
    missing = [name for name in names if not hasattr(module, name)]
    assert not missing, f"{new} lacks {missing} (4.3 path {old})"


def test_old_paths_are_gone() -> None:
    still_there = []
    for old, _new, _names in _rows():
        try:
            importlib.import_module(old)
        except ImportError:
            continue
        still_there.append(old)
    assert not still_there
