# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A configured CSV separator is checked against the project file itself (#694).

Equivalence classes: pipe file with an explicit comma separator, pipe file with a comma default, comma file with
a comma separator, a one-column file, and a pipe file with the project default. The first two are positives; the
rest are negative controls that must not emit the DM408 warning.

Checked-in CSV fixtures live under tests_ce/unit_tests/test_authoring/fixtures/csv_separator/; XML descriptors are
written by the test into a temp project so the same source file can be exercised through lint, dry-run and Build.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.authoring.adapters.validator import _effective_default_separators
from datamimic_ce.engine.dsl.api import parse_xml_source
from datamimic_ce.interfaces.cli import app
from tests_ce.authoring_project import write_project

_SOURCE = "data/entity/rows.ent.csv"
_FIXTURES = Path(__file__).parent / "fixtures" / "csv_separator"


def _descriptor(name: str) -> str:
    return (_FIXTURES / name).read_text(encoding="utf-8")


def _project(root: Path, csv_fixture: str, descriptor_fixture: str) -> None:
    (root / "data/entity").mkdir(parents=True, exist_ok=True)
    (root / _SOURCE).write_text(_descriptor(csv_fixture), encoding="utf-8", newline="\n")
    write_project(
        root,
        _descriptor(descriptor_fixture),
        version="5.0",
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 2}],
    )


def _payload(root: Path, command: str) -> dict[str, object]:
    target = str(root) if command == "build" else str(root / "datamimic.xml")
    result = CliRunner().invoke(app, ["authoring", command, target])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert isinstance(payload, dict)
    return payload


def _separator_findings(payload: dict[str, object]) -> list[dict[str, object]]:
    diagnostics = payload["diagnostics"]
    assert isinstance(diagnostics, list)
    return [item for item in diagnostics if isinstance(item, dict) and item.get("rule") == "DM408"]


def test_nested_includes_inherit_their_own_ancestry_not_previous_siblings() -> None:
    entry = parse_xml_source(_descriptor("nested_entry.xml"))
    steps = {
        "sibling.xml": parse_xml_source(_descriptor("nested_sibling.xml")),
        "parent.xml": parse_xml_source(_descriptor("nested_parent.xml")),
        "child.xml": parse_xml_source(_descriptor("nested_child.xml")),
    }
    assert _effective_default_separators(entry, steps, "parent.xml") == (",",)
    assert _effective_default_separators(entry, steps, "child.xml") == (",",)
    assert _effective_default_separators(entry, steps, "sibling.xml") == (";",)
    steps["parent.xml"] = parse_xml_source(_descriptor("nested_parent_inherit.xml"))
    assert _effective_default_separators(entry, steps, "child.xml") == ("|",)


@pytest.mark.parametrize("entry", ["shared_pipe_first.xml", "shared_comma_first.xml"])
@pytest.mark.parametrize("common", ["pipe_default_pipe.xml", "pipe_explicit_comma.xml"])
def test_shared_step_checks_all_parent_defaults_in_either_order(tmp_path: Path, entry: str, common: str) -> None:
    _project(tmp_path, "pipe_rows.ent.csv", entry)
    for path, fixture in (
        ("pipe.xml", "shared_pipe_parent.xml"),
        ("comma.xml", "shared_comma_parent.xml"),
        ("common.xml", common),
    ):
        (tmp_path / path).write_text(_descriptor(fixture), encoding="utf-8")
    findings = _separator_findings(_payload(tmp_path, "lint"))
    assert len(findings) == 1
    assert findings[0]["actual"] == "|"
    assert findings[0]["location"]["file"] == "common.xml"


def test_distinct_sources_on_one_line_each_report_a_warning(tmp_path: Path) -> None:
    _project(tmp_path, "pipe_rows.ent.csv", "two_sources_one_line.xml")
    (tmp_path / "data/entity/other.ent.csv").write_text(_descriptor("pipe_rows.ent.csv"), encoding="utf-8")
    findings = _separator_findings(_payload(tmp_path, "lint"))
    assert len(findings) == 2
    assert all(finding["location"]["line"] == 1 for finding in findings)


@pytest.mark.parametrize(
    ("descriptor_fixture", "attribute"),
    [
        ("pipe_explicit_comma.xml", "separator"),
        ("pipe_default_comma.xml", "source"),
    ],
    ids=["explicit-separator", "setup-default-separator"],
)
def test_a_pipe_file_read_with_a_comma_is_located_in_every_channel(
    tmp_path: Path, descriptor_fixture: str, attribute: str
) -> None:
    _project(tmp_path, "pipe_rows.ent.csv", descriptor_fixture)
    for command in ("lint", "dry-run", "build"):
        payload = _payload(tmp_path, command)
        findings = _separator_findings(payload)
        assert len(findings) == 1, payload
        finding = findings[0]
        assert finding["severity"] == "warning"
        assert finding["code"] == "validation"
        assert finding["rule"] == "DM408"
        assert 'separator=","' in str(finding["message"])
        assert '"|"' in str(finding["message"])
        assert finding["actual"] == "|"
        assert 'source separator to "|"' in str(finding["remediation"])
        assert 'rewrite the file with ","' in str(finding["remediation"])
        location = finding["location"]
        assert isinstance(location, dict)
        assert location["file"] == "datamimic.xml"
        assert location["line"] == 2
        assert location["element"] == "generate"
        assert location["attribute"] == attribute
    assert _payload(tmp_path, "build")["outcome"] == "ready"


@pytest.mark.parametrize(
    ("csv_fixture", "descriptor_fixture"),
    [
        ("comma_rows.ent.csv", "comma_explicit_comma.xml"),
        ("one_column.ent.csv", "one_column_explicit_comma.xml"),
        ("pipe_rows.ent.csv", "pipe_default_pipe.xml"),
    ],
    ids=["comma-file-with-comma", "one-column-file", "pipe-file-with-default"],
)
def test_matching_and_single_column_files_have_no_false_positive(
    tmp_path: Path, csv_fixture: str, descriptor_fixture: str
) -> None:
    _project(tmp_path, csv_fixture, descriptor_fixture)
    for command in ("lint", "dry-run", "build"):
        assert _separator_findings(_payload(tmp_path, command)) == [], command


@pytest.mark.parametrize(
    "tail", ["x" * 9000, "x" * (8191 - len("id|name\n1|north\n2|south\n")) + "é" * 20, '"unfinished\n' + "x" * 9000]
)
def test_large_csv_discards_incomplete_trailing_record(tmp_path: Path, tail: str) -> None:
    _project(tmp_path, "pipe_rows.ent.csv", "pipe_explicit_comma.xml")
    (tmp_path / _SOURCE).write_text("id|name\n1|north\n2|south\n" + tail, encoding="utf-8")
    findings = _separator_findings(_payload(tmp_path, "lint"))
    assert len(findings) == 1
    assert findings[0]["actual"] == "|"


def test_complete_csv_without_final_newline_is_still_checked(tmp_path: Path) -> None:
    _project(tmp_path, "pipe_rows.ent.csv", "pipe_explicit_comma.xml")
    (tmp_path / _SOURCE).write_text("id|name\n1|north", encoding="utf-8")
    assert len(_separator_findings(_payload(tmp_path, "lint"))) == 1


def test_quoted_pipe_file_with_comma_separator_is_detected(tmp_path: Path) -> None:
    _project(tmp_path, "quoted_pipe_rows.ent.csv", "pipe_explicit_comma.xml")
    assert len(_separator_findings(_payload(tmp_path, "lint"))) == 1


def test_a_source_in_an_included_step_is_located_by_that_step(tmp_path: Path) -> None:
    (tmp_path / "data/entity").mkdir(parents=True)
    (tmp_path / _SOURCE).write_text(
        (_FIXTURES / "pipe_rows.ent.csv").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    (tmp_path / "step.xml").write_text(
        (
            f'<setup>\n  <generate name="rows" source="{_SOURCE}" separator="," '
            'distribution="ordered" target="JSON"/>\n</setup>'
        ),
        encoding="utf-8",
        newline="\n",
    )
    write_project(
        tmp_path,
        '<setup rngSeed="7"><include uri="step.xml"/></setup>',
        version="5.0",
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 2}],
    )
    for command in ("lint", "dry-run", "build"):
        findings = _separator_findings(_payload(tmp_path, command))
        assert len(findings) == 1, (command, findings)
        location = findings[0]["location"]
        assert isinstance(location, dict)
        assert location["file"] == "step.xml"
        assert location["line"] == 2
        assert location["attribute"] == "separator"
    assert _payload(tmp_path, "build")["outcome"] == "ready"


@pytest.mark.parametrize(
    ("entry_default", "step_default", "expect_warning"),
    [
        (' defaultSeparator=","', "", True),  # inherited comma from entry
        (' defaultSeparator="|"', "", False),  # inherited pipe from entry
        (' defaultSeparator=","', ' defaultSeparator="|"', False),  # step-local override to pipe
        (' defaultSeparator="|"', ' defaultSeparator=","', True),  # step-local override to comma
    ],
    ids=["inherited-comma", "inherited-pipe", "step-override-to-pipe", "step-override-to-comma"],
)
def test_included_step_honors_inherited_and_local_default_separator(
    tmp_path: Path, entry_default: str, step_default: str, expect_warning: bool
) -> None:
    (tmp_path / "data/entity").mkdir(parents=True)
    (tmp_path / _SOURCE).write_text(
        (_FIXTURES / "pipe_rows.ent.csv").read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
    )
    (tmp_path / "step.xml").write_text(
        (
            f"<setup{step_default}>\n"
            f'  <generate name="rows" source="{_SOURCE}" distribution="ordered" target="JSON"/>\n'
            "</setup>"
        ),
        encoding="utf-8",
        newline="\n",
    )
    write_project(
        tmp_path,
        f'<setup rngSeed="7"{entry_default}><include uri="step.xml"/></setup>',
        version="5.0",
        expectations=[{"kind": "exact_count", "subject": {"kind": "product", "product": "rows"}, "count": 2}],
    )
    for command in ("lint", "dry-run", "build"):
        findings = _separator_findings(_payload(tmp_path, command))
        if expect_warning:
            assert len(findings) == 1, (command, findings)
            location = findings[0]["location"]
            assert isinstance(location, dict)
            assert location["file"] == "step.xml"
            assert location["attribute"] == "source"
        else:
            assert findings == [], (command, findings)
