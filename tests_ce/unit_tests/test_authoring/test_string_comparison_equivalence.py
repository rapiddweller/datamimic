# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""Decision logic that dropped string-literal comparisons (#915) keeps its outcomes.

The fixture holds the outcomes the code produced before the change (commit 76d771c6). A difference is a defect in
the code, not in the table."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import pytest
from lxml import etree

from datamimic_ce.authoring.adapters.linter import lint_descriptor, lint_source
from datamimic_ce.authoring.domain.capture import CapturedObjectId
from datamimic_ce.authoring.domain.common import validate_workspace_descriptor_path
from datamimic_ce.authoring.domain.dm_json import DmJsonNodeV1
from datamimic_ce.authoring.domain.expectations import expectation_repair
from datamimic_ce.authoring.domain.include_sites import IncludeSite
from datamimic_ce.authoring.domain.project_scaffold import ProjectScaffold
from datamimic_ce.authoring.domain.requests import BuildRequestV5, validate_editable_project_path
from datamimic_ce.authoring.domain.row_conditions import parse_row_condition
from datamimic_ce.authoring.domain.script_semantics import iterates_a_set, python_library_refusal
from datamimic_ce.authoring.domain.static_descriptors import _opaque
from datamimic_ce.authoring.domain.validation import validation_diagnostics
from datamimic_ce.authoring.projection.acceptance import _count, _count_per_invocation


def _outcome(call: Callable[[], object]) -> str:
    try:
        return repr(call())
    except Exception as error:  # the type and text are the outcome
        return f"{type(error).__name__}: {error}"


def _descriptor_path(text: str) -> str:
    return _outcome(lambda: validate_workspace_descriptor_path(PurePosixPath(text)))


def _object_id(text: object) -> str:
    return _outcome(lambda: CapturedObjectId(text).value)  # type: ignore[arg-type]


def _comment(text: str) -> str:
    return _outcome(lambda: DmJsonNodeV1(kind="setup", comment=text).comment)


def _lint(body: str) -> str:
    result = lint_source(body)
    return repr(sorted(repr(d.model_dump(mode="json")) for d in result.diagnostics))


def _lint_missing_include(uri: str) -> str:
    body = f'<setup><include uri="{uri}"/><generate name="g" count="1"><key name="k" type="int"/></generate></setup>'
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "model.xml"
        path.write_text(body, encoding="utf-8")
        result = lint_descriptor(path)
    return repr(sorted((d.rule, d.message, d.fix_hint) for d in result.diagnostics if d.rule == "DM405"))


def _validation(model: str, payload: str) -> str:
    def run() -> object:
        try:
            if model == "json":
                BuildRequestV5.model_validate_json(payload)
            else:
                BuildRequestV5.model_validate(eval(payload))  # noqa: S307 - literal test payloads
        except Exception as error:
            return [
                (d.path, d.message, d.expected, d.allowed_values, d.location, d.remediation)
                for d in validation_diagnostics(error)  # type: ignore[arg-type]
            ]
        return "valid"

    return _outcome(run)


def _node(**properties: object) -> DmJsonNodeV1:
    return DmJsonNodeV1(kind="generate", properties=properties)  # type: ignore[arg-type]


def _include(uri: str) -> str:
    site = IncludeSite(etree.Element("include"), uri)
    return repr((site.xml_path, site.inspection_path))


def _opaque_element(xml: str) -> str:
    return repr(_opaque(etree.fromstring(xml)))


def _scaffold(**fields: object) -> str:
    request = BuildRequestV5.model_validate(fields)
    scaffold = ProjectScaffold.from_starter(
        pattern=None,  # type: ignore[arg-type]
        entry_xml="<setup/>",
        acceptance=request,
    )
    return repr(scaffold.files[1].content)


def _row_condition(text: str) -> str:
    return _outcome(lambda: parse_row_condition(text) and "parsed")


def _gen(attributes: str, tag: str = "generate", extra: str = "") -> str:
    return f'<setup><{tag} name="g" {attributes}><key name="k" type="int"/>{extra}</{tag}></setup>'


CASES: dict[str, Callable[[], str]] = {}


def _case(name: str, call: Callable[[], str]) -> None:
    CASES[name] = call


for _text in (
    "a/b.xml",
    "../x.xml",
    "a/../b.xml",
    "a\\b.xml",
    ".",
    "/abs.xml",
    "a/..b",
    "a/b..",
    "..",
    "a//b",
    "a/./b",
    "dir/..\n",
    "..\n",
    "a/..\nb",
    "a\\\n",
    "a/b\n",
):
    _case(f"path:{_text}", lambda text=_text: _descriptor_path(text))
for _text in ("a.xml", "a.XML", "build.json", "acceptance/build.json", "a.txt", "dir/b.Xml"):
    _case(f"editable:{_text}", lambda text=_text: _outcome(lambda: validate_editable_project_path(PurePosixPath(text))))
for _value in (
    "0123456789abcdef01234567",
    "0123456789ABCDEF01234567",
    "0123456789abcdef0123456",
    "g" * 24,
    "",
    "a" * 25,
):
    _case(f"objectid:{_value}", lambda value=_value: _object_id(value))
_case("objectid:newline", lambda: _object_id("0123456789abcdef0123456\n"))
_case("objectid:int", lambda: _object_id(7))
for _text in ("ok", "a--b", "a-", "-a", "--", "  x- ", "a - b", "a-\n", "\ta-b-c\t"):
    _case(f"comment:{_text!r}", lambda text=_text: _comment(text))
for _gen_attrs in (
    'count="0" target="mongodb.upsert"',
    'count="0" target="mongodb"',
    'count="00" target="mongodb.upsert"',
    'count="3" target="mongodb.upsert"',
    'count="0"',
    'target="x.upsert"',
    'count="0" target="a,b.upsert"',
):
    _case(f"upsert:{_gen_attrs}", lambda attrs=_gen_attrs: _lint(_gen(attrs)))
for _generator in (
    "IntegerGenerator(min=1,max=3)",
    "IntegerGenerator(max=3)",
    "IntegerGenerator()",
    "IntegerGenerator(step=1)",
    "StringGenerator()",
    "xIntegerGenerator(min=1)",
):
    _case(
        f"range:{_generator}",
        lambda generator=_generator: _lint(
            f'<setup><generate name="g" count="2"><key name="k" generator="{generator}"/></generate></setup>'
        ),
    )
for _script in ("__import__('os')", "__x__.f", "__var__ + 1", "ok.field", "f(__import__)", "__builtins__"):
    _case(
        f"interp:{_script}",
        lambda script=_script: _lint(
            f'<setup><generate name="g" count="2"><key name="k" script="{script}"/></generate></setup>'
        ),
    )
for _nested in (
    '<nestedKey name="n" type="dict"><key name="a" values="(1,2)"/></nestedKey>',
    '<nestedKey name="n" type="list" count="2"><key name="a" values="(1,2)"/></nestedKey>',
    '<nestedKey name="n" type="dict" count="2"><key name="a" values="(1,2)"/></nestedKey>',
    '<nestedKey name="n" type="list"><key name="a" values="(1,2)"/></nestedKey>',
):
    _case(
        f"nested:{_nested}",
        lambda nested=_nested: _lint(f'<setup><generate name="g" count="2">{nested}</generate></setup>'),
    )
for _uri in ("{x}.xml", "x{y}.xml", "", "missing.xml", "a:b.xml", "a\\b.xml", "}.xml"):
    _case(
        f"missing-include:{_uri}",
        lambda uri=_uri: _lint_missing_include(uri),
    )
for _uri in ("a.xml", "a.XML", "dir/a.xml", "a.txt", ".xml", "a b.xml", "a:b.xml", "/x.xml", "x{y}.xml", "a.xml.bak"):
    _case(f"include:{_uri}", lambda uri=_uri: _include(uri))
for _element in (
    '<variable name="v" source="s"/>',
    '<variable name="v" source=""/>',
    '<variable name="v"/>',
    '<key name="k" generator="G(1)"/>',
    '<key name="k" generator="G"/>',
    '<key name="k" converter="C("/>',
    '<key name="k" name2="a{b"/>',
    '<key name="k" name2="a}b"/>',
    '<key name="k" name2="ab"/>',
):
    _case(f"opaque:{_element}", lambda element=_element: _opaque_element(element))
for _source in (
    "x = set()",
    "x = frozenset([1])",
    "for a in set(['a']): pass",
    "sorted(set(['a']))",
    "sorted(set(['a']), key=len)",
    "max(set(['a']), key=len)",
    "max(set(['a']))",
    "len(set(['a']))",
    "list(set(['a']))",
    "{1,2} - {2}",
    "d.keys() - e.keys()",
    "x in {'a'}",
):
    _case(f"set:{_source}", lambda source=_source: repr(iterates_a_set(source)))
for _source in (
    "import os",
    "import re\nre.compile('a')",
    "compile('a','b','exec')",
    "x = open('f')",
    "print.__self__.open",
    "d['__builtins__']",
    "d['__import__']",
    "x = __import__",
    "x.__globals__",
    "x.__builtins__",
    "x.exec",
    "getattr(a, 'b')",
    "vars()",
    "def f():\n    import json",
    "x = b'__builtins__'",
    "x = 3",
    "x = delattr",
    "x = setattr",
    "x = print",
):
    for _seeded in (False, True):
        _case(
            f"library:{_seeded}:{_source}",
            lambda source=_source, seeded=_seeded: repr(python_library_refusal(source, seeded=seeded)),
        )
for _items in (
    (),
    ("expectations",),
    ("expectations", 0),
    ("expectations", 0, "exact_count"),
    ("expectation", "exact_count"),
):
    for _tail in (
        (),
        ("subject",),
        ("child", "product"),
        ("parent", "kind"),
        ("child", "subject"),
        ("child", "field"),
        ("other", "product"),
        ("subject", "product"),
        ("parent_field",),
        ("child_field",),
    ):
        for _kind in ("foreign_key", "per_parent_count", "unique"):
            location = (
                (*_items[:-1], _kind, *_tail) if _items and _items[-1] == "exact_count" else (*_items, _kind, *_tail)
            )
            _case(f"repair:{location}", lambda location=location: _outcome(lambda: expectation_repair(location)))
for _name, _model, _payload in (
    ("json-bad", "json", "{"),
    ("json-trailing", "json", '{"version": "5.0",'),
    ("tag", "py", "{'expectations': [{'kind': 'nope'}]}"),
    ("enum", "py", "{'version': '4.0'}"),
    ("type", "py", "{'expectations': 3}"),
    ("missing", "py", "{'expectations': [{'kind': 'exact_count'}]}"),
    (
        "scope",
        "py",
        "{'expectations': [{'kind': 'unique', 'subject': {'kind': 'product', 'product': 'a'}, "
        "'field': 'f', 'scope': 'x'}]}",
    ),
    (
        "misplaced",
        "py",
        "{'expectations': [{'kind': 'foreign_key', 'child': {'product': 'a', 'field': 'f'}, "
        "'parent': {'product': 'b', 'field': 'i'}}]}",
    ),
    ("per-parent", "py", "{'expectations': [{'kind': 'per_parent_count', 'parent': 'a', 'child': 'b', 'count': 1}]}"),
    ("valid", "py", "{}"),
):
    _case(f"validation:{_name}", lambda model=_model, payload=_payload: _validation(model, payload))
for _text in ("len(a) > 1", "len(a, b)", "len(a, key=1)", "abs(a)", "a.len(b)", "len", "len(*a)", "x.y(len)"):
    _case(f"condition:{_text}", lambda text=_text: _row_condition(text))
for _fields in (
    {},
    {"max_count": 5},
    {"max_count": 10},
    {"expectations": [{"kind": "exact_count", "subject": {"kind": "product", "product": "p"}, "count": 2}]},
):
    _case(f"scaffold:{_fields}", lambda fields=_fields: _scaffold(**fields))
for _properties in (
    {},
    {"count": 3},
    {"count": "3"},
    {"count": "x"},
    {"count": ""},
    {"count": "-1"},
    {"start": "2024-01-01", "end": "2024-01-02", "interval": "1h"},
    {"start": "2024-01-01", "end": "2024-01-02", "interval": "1h", "count": 2},
    {"start": "2024-01-01", "end": "2024-01-02", "interval": "1h", "count": "x"},
    {"start": "2026-01-01T00:00:00", "end": "2026-01-01T03:00:00", "interval": "PT1H"},
    {"start": "2026-01-01T00:00:00", "end": "2026-01-01T03:00:00", "interval": "PT1H", "count": 2},
    {"start": "2026-01-01T00:00:00", "end": "2026-01-01T03:00:00", "interval": "PT1H", "count": "x"},
    {"start": "2024-01-01"},
    {"start": "2024-01-01", "count": "x"},
    {"source": "s"},
    {"source": "s", "traversal_count": 2},
    {"source": "s", "count": 3},
):
    _case(f"count:{_properties}", lambda properties=_properties: _outcome(lambda: _count(_node(**properties), ())))
    _case(
        f"count-per-invocation:{_properties}",
        lambda properties=_properties: _outcome(lambda: _count_per_invocation(_node(**properties))),
    )

EXPECTED: dict[str, str] = json.loads(
    (Path(__file__).parent / "fixtures" / "string_comparison_outcomes_76d771c6.json").read_text(encoding="utf-8")
)


def outcomes() -> dict[str, str]:
    return {name: call() for name, call in CASES.items()}


@pytest.mark.parametrize("name", sorted(CASES))
def test_outcome_matches_the_one_before_the_change(name: str) -> None:
    assert CASES[name]() == EXPECTED[name]
