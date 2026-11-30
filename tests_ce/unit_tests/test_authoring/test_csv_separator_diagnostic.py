# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A configured CSV separator is checked against the project file itself (#694).

Equivalence classes: pipe file with an explicit comma separator, pipe file with a comma default, comma file with
a comma separator, a one-column file, and a pipe file with the project default. The first two are positives; the
rest are negative controls that must not emit the DM408 warning.
"""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.interfaces.cli import app
from tests_ce.authoring_project import write_project

_SOURCE = "data/entity/rows.ent.csv"


def _project(root: Path, content: str, setup_attributes: str, source_attributes: str) -> None:
    (root / "data/entity").mkdir(parents=True, exist_ok=True)
    (root / _SOURCE).write_text(content, encoding="utf-8", newline="\n")
    write_project(
        root,
        f'<setup rngSeed="7"{setup_attributes}>\n'
        f'  <generate name="rows" source="{_SOURCE}" distribution="ordered" target="JSON"{source_attributes}/>\n'
        "</setup>",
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


@pytest.mark.parametrize(
    ("setup_attributes", "source_attributes", "attribute"),
    [
        ("", ' separator=","', "separator"),
        (' defaultSeparator=","', "", "source"),
    ],
    ids=["explicit-separator", "setup-default-separator"],
)
def test_a_pipe_file_read_with_a_comma_is_located_in_every_channel(
    tmp_path: Path, setup_attributes: str, source_attributes: str, attribute: str
) -> None:
    _project(tmp_path, "id|name\n1|north\n2|south\n", setup_attributes, source_attributes)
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
        location = finding["location"]
        assert isinstance(location, dict)
        assert location["file"] == "datamimic.xml"
        assert location["line"] == 2
        assert location["element"] == "generate"
        assert location["attribute"] == attribute
    assert _payload(tmp_path, "build")["outcome"] == "ready"


@pytest.mark.parametrize(
    ("content", "setup_attributes", "source_attributes"),
    [
        ("id,name\n1,north\n2,south\n", "", ' separator=","'),
        ("id\n1\n2\n", "", ' separator=","'),
        ("id|name\n1|north\n2|south\n", "", ""),
    ],
    ids=["comma-file-with-comma", "one-column-file", "pipe-file-with-default"],
)
def test_matching_and_single_column_files_have_no_false_positive(
    tmp_path: Path, content: str, setup_attributes: str, source_attributes: str
) -> None:
    _project(tmp_path, content, setup_attributes, source_attributes)
    for command in ("lint", "dry-run", "build"):
        assert _separator_findings(_payload(tmp_path, command)) == [], command


def test_a_source_in_an_included_step_is_located_by_that_step(tmp_path: Path) -> None:
    (tmp_path / "data/entity").mkdir(parents=True)
    (tmp_path / _SOURCE).write_text("id|name\n1|north\n2|south\n", encoding="utf-8", newline="\n")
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
    (tmp_path / _SOURCE).write_text("id|name\n1|north\n2|south\n", encoding="utf-8", newline="\n")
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
