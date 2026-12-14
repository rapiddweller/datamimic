# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Regex rewrites for #915 keep the matches of the base patterns, including newline variants."""

from __future__ import annotations

import inspect
import re
import time

import pytest

from datamimic_ce.authoring.domain import dm_json
from datamimic_ce.domains.registry import generators

# Base-derived patterns, copied verbatim from origin/development 2f4e7b83.
_OLD_HIDDEN = re.compile(r"\.|__pycache__\Z")
_OLD_COMMENT = re.compile(r"--|-\Z")
_OLD_PARAMETER = re.compile(r"^(\*{0,2}[A-Za-z_]\w*)(?:\s+\([^)]*\))?\s*:\s*(.*)$")
_NEW_HIDDEN = re.compile(r"(?:\.|__pycache__\Z)")

_NAMES = [
    ".git", ".", "..x", "__pycache__", "__pycache__\n", "__pycache__x", "x__pycache__", "src", "", "a.b", "\n.",
]  # fmt: skip
_COMMENTS = ["", "-", "--", "a-", "a--b", "a-b", "a-\n", "-\n", "a\n-", "---", "a - b", "\n"]
_LINES = [
    "x: y", "x : y", "x:", "x (int): y", "x  (int) : y", "x (int", "x (a)(b): c", "*a: b", "**kw (dict): d", "**: x",
    "1x: y", "x\n: y", "x: y\nz", "x:\n", "x: a: b", "x (int)", "x\t:\ty", "", ":", "x (): y", "x y: z",
]  # fmt: skip


@pytest.mark.parametrize("name", _NAMES)
def test_hidden_name_pattern_keeps_match(name: str) -> None:
    assert bool(_NEW_HIDDEN.match(name)) == bool(_OLD_HIDDEN.match(name))


@pytest.mark.parametrize("text", _COMMENTS)
def test_invalid_comment_pattern_keeps_search(text: str) -> None:
    assert bool(dm_json._INVALID_XML_COMMENT.search(text)) == bool(_OLD_COMMENT.search(text))


@pytest.mark.parametrize("line", _LINES)
def test_parameter_line_keeps_name_and_summary(line: str) -> None:
    old = _OLD_PARAMETER.match(line)
    new = generators._PARAMETER_LINE.match(line)
    assert (new is None) == (old is None)
    if old is not None and new is not None:
        assert new.group(1) == old.group(1)
        assert generators._one_line(new.group(2)) == generators._one_line(old.group(2))


def test_parameter_summaries_unchanged_for_every_registered_generator() -> None:
    names = generators.generator_namespace()
    assert names
    checked = 0
    for generator_type in names.values():
        for doc in (
            inspect.getdoc(generator_type),
            inspect.getdoc(inspect.getattr_static(generator_type, "__init__")),
        ):
            for raw in (doc or "").splitlines():
                line = raw.strip()
                old = _OLD_PARAMETER.match(line)
                new = generators._PARAMETER_LINE.match(line)
                assert (new is None) == (old is None), line
                if old is not None and new is not None:
                    checked += 1
                    assert new.group(1) == old.group(1)
                    assert generators._one_line(new.group(2)) == generators._one_line(old.group(2))
    assert checked > 0


@pytest.mark.parametrize(
    "line",
    [
        "a" + " " * 50_000 + "x",
        "a (" + "(" * 50_000,
        "a" + " " * 50_000 + ":" + " " * 50_000 + "\n" + "x",
        "a" + "_" * 50_000,
    ],
)
def test_parameter_line_adversarial_input_finishes_fast(line: str) -> None:
    started = time.perf_counter()
    generators._PARAMETER_LINE.match(line)
    assert time.perf_counter() - started < 0.5
