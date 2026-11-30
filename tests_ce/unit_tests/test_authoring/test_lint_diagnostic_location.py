# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""#649: lint findings carry the same structured location as Build diagnostics.

Each checked-in fixture is one input class: a rule finding, an XML syntax error, a clean negative control, and an
included step. The legacy `file` and `line` fields stay in place; `location` is additive.
"""

import shutil
from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.linter import lint_descriptor
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, LintRequest
from datamimic_ce.authoring.domain.xml_diagnostics import _diagnostic_dicts
from datamimic_ce.engine.dsl.api import DescriptorParser
from datamimic_ce.errors import IssueCode, parser_validation_error
from datamimic_ce.errors.context import DescriptorLocation

_FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_rule_finding_has_the_build_location_shape_without_losing_legacy_fields() -> None:
    path = _FIXTURES / "issue_649_rule.xml"
    result = lint_descriptor(path)

    assert result.file == str(path)
    assert result.location is not None
    assert result.location.file == path.name
    [finding] = [item for item in result.diagnostics if item.rule == "DM104"]
    assert finding.line == 2
    assert finding.location is not None
    assert (finding.location.file, finding.location.line) == (path.name, finding.line)
    assert finding.location.column is None  # lxml gives an element a line, never a column
    assert (finding.location.element, finding.location.attribute) == ("generate", "name")
    assert finding.location.include_chain == ()
    assert finding.name is None  # the top-level lint field is unchanged
    concise = _diagnostic_dicts([finding], detailed=False)[0]
    assert concise["line"] == finding.line
    assert concise["location"] == finding.location.model_dump()


def test_syntax_error_names_the_column_the_parser_reported() -> None:
    path = _FIXTURES / "issue_649_syntax.xml"
    result = lint_descriptor(path)

    [finding] = [item for item in result.diagnostics if item.rule == "DM001"]
    assert finding.line == 3
    assert finding.location is not None
    assert (finding.location.file, finding.location.line, finding.location.column) == (path.name, 3, 9)


def test_clean_descriptor_has_a_result_location_but_no_finding() -> None:
    path = _FIXTURES / "issue_649_clean.xml"
    result = lint_descriptor(path)

    assert result.ok and not result.diagnostics
    assert result.location is not None
    assert result.location.file == path.name


def test_engine_phase_uses_the_engine_location(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise parser_validation_error(
            code=IssueCode.PARSER_DESCRIPTOR_INVALID_XML,
            reason="unclosed tag",
            location=DescriptorLocation(
                "key", attribute="count", descriptor_path="issue_649_clean.xml", line=4, column=3
            ),
        )

    monkeypatch.setattr(DescriptorParser, "parse", fail)
    result = lint_descriptor(_FIXTURES / "issue_649_clean.xml")

    [finding] = [item for item in result.diagnostics if item.rule == "DM000"]
    assert finding.line == 4
    assert finding.location is not None
    assert (finding.location.file, finding.location.line, finding.location.column) == (
        "issue_649_clean.xml",
        4,
        3,
    )
    assert (finding.location.element, finding.location.attribute) == ("key", "count")


def test_public_lint_keeps_the_step_location_and_its_include_chain(tmp_path: Path) -> None:
    (tmp_path / "model").mkdir()
    shutil.copyfile(_FIXTURES / "issue_649_step.xml", tmp_path / "model" / "issue_649_step.xml")
    entry = (_FIXTURES / "issue_649_entry.xml").read_text(encoding="utf-8")
    (tmp_path / PROJECT_ENTRY_PATH).write_text(entry, encoding="utf-8", newline="\n")

    result = create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=entry))

    [finding] = [item for item in result.diagnostics if item.rule == "DM104"]
    assert finding.location is not None
    assert finding.location.file == "model/issue_649_step.xml"
    assert (finding.location.line, finding.location.element) == (2, "generate")
    assert finding.location.include_chain == ("datamimic.xml",)
