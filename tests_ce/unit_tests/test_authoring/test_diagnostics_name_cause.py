# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""A failed Build, lint or bounded run names the cause, not only a title or a generic refusal (#692)."""

from pathlib import Path

import pytest

from datamimic_ce.authoring import create_authoring_application
from datamimic_ce.authoring.adapters.bounded_executor import CeBoundedExecutor
from datamimic_ce.authoring.domain.requests import PROJECT_ENTRY_PATH, BoundedExecutionRequest, LintRequest
from datamimic_ce.errors.codes import IssueCode


def _failure(xml: str):
    evidence = CeBoundedExecutor().execute(BoundedExecutionRequest(xml=xml, max_count=20))
    (diagnostic,) = evidence.diagnostics
    assert isinstance(diagnostic.code, IssueCode)
    return diagnostic


def _lint(tmp_path: Path, xml: str):
    (tmp_path / PROJECT_ENTRY_PATH).write_text(xml, encoding="utf-8")
    return create_authoring_application(tmp_path, descriptor_path=PROJECT_ENTRY_PATH).lint(LintRequest(xml=xml))


def test_unique_values_pool_names_the_key_the_count_and_the_line() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1">
    <generate name="rows" count="20" target="CSV">
        <key name="color" values="('red', 'green', 'blue')" unique="true"/>
    </generate>
</setup>"""
    )
    assert "<key 'color' unique> exhausted: only 3 distinct values" in diagnostic.message
    assert diagnostic.code is IssueCode.TASK_KEY_UNIQUE_EXHAUSTED
    assert diagnostic.path == ("descriptor", "model.xml", "key", "unique")
    assert diagnostic.location is not None and diagnostic.location.line == 3


def test_unique_values_pool_that_is_large_enough_runs() -> None:
    xml = """<setup rngSeed="1"><generate name="rows" count="3" target="CSV">
        <key name="color" values="('red', 'green', 'blue')" unique="true"/></generate></setup>"""
    assert CeBoundedExecutor().execute(BoundedExecutionRequest(xml=xml, max_count=20)).diagnostics == ()


def test_unique_generator_that_repeats_names_the_key_and_the_distinct_values() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1"><generate name="rows" count="5" target="CSV">
        <key name="flag" generator="BooleanGenerator" unique="true"/></generate></setup>"""
    )
    assert "<key 'flag' unique> exhausted: only 2 distinct values" in diagnostic.message
    assert diagnostic.location is not None and diagnostic.location.attribute == "unique"


def test_int_on_text_names_the_error_type_the_line_and_keeps_text_as_text() -> None:
    # Behavior change (#486): before, the message said only "Failed to evaluate expression 'configured expression':
    # ValueError."; now it names the script's key and product but never echoes the value that the script read.
    diagnostic = _failure(
        """<setup rngSeed="1">
    <generate name="rows" count="2" target="CSV">
        <variable name="branch" values="('B01', 'B02')"/>
        <key name="n" script="int(branch)"/>
    </generate>
</setup>"""
    )
    assert "script of <key> n in product rows" in diagnostic.message
    assert diagnostic.message.endswith("ValueError.")
    assert "B01" not in diagnostic.message and "B01" not in (diagnostic.remediation or "")  # a value is never shown
    assert diagnostic.path == ("descriptor", "model.xml", "key", "script")
    assert diagnostic.location is not None and diagnostic.location.line == 4
    assert "rejected the value" in (diagnostic.remediation or "")
    assert "cast" not in (diagnostic.remediation or "").lower()


def test_a_script_without_a_key_statement_keeps_the_generic_expression_label() -> None:
    """Negative control: only a value task knows a statement name; a bare evaluator must not invent one."""
    from datamimic_ce.engine.runtime.scripting.evaluation import evaluate_python
    from datamimic_ce.errors.base import TaskConfigError

    with pytest.raises(TaskConfigError) as raised:
        evaluate_python("ghost + 1", {}, {})
    assert "configured expression" in str(raised.value)
    assert "<key>" not in str(raised.value)


def test_a_value_error_that_is_no_conversion_gets_the_same_hint_without_the_value() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1"><generate name="rows" count="2" target="CSV">
        <variable name="branch" values="('B01', 'B02')"/>
        <key name="n" script="[1, 2].index('x')"/></generate></setup>"""
    )
    remediation = diagnostic.remediation or ""
    assert diagnostic.message.endswith("ValueError.")
    assert "rejected the value" in remediation
    assert "cast" not in remediation.lower() and "B01" not in remediation and "'x'" not in remediation


def test_a_zero_division_gets_a_generic_hint_not_the_csv_cast_advice() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1"><generate name="rows" count="2" target="CSV">
        <key name="n" script="1/0"/></generate></setup>"""
    )
    remediation = diagnostic.remediation or ""
    assert diagnostic.message.endswith("ZeroDivisionError.")
    assert "cast" not in remediation.lower() and "arrive as strings" not in remediation


def test_a_type_error_keeps_the_cast_remediation_that_fits_text_plus_number() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1"><generate name="rows" count="2" target="CSV">
        <variable name="branch" values="('B01', 'B02')"/><key name="n" script="branch + 1"/></generate></setup>"""
    )
    assert "wrong structure" in diagnostic.message
    assert "cast: int(parent.col)" in (diagnostic.remediation or "")


def test_a_failed_name_lookup_keeps_the_scope_remediation() -> None:
    diagnostic = _failure(
        """<setup rngSeed="1"><generate name="rows" count="2" target="CSV">
        <key name="n" script="ghost + 1"/></generate></setup>"""
    )
    assert "NameError: name 'ghost' is not defined" in diagnostic.message
    assert "cast: int(parent.col)" in (diagnostic.remediation or "")


def test_mistyped_element_with_open_and_close_tag_is_named_by_dm101(tmp_path: Path) -> None:
    result = _lint(
        tmp_path,
        """<setup rngSeed="1">
    <generat name="rows" count="2" target="CSV">
        <key name="id" generator="IncrementGenerator"/>
    </generat>
</setup>""",
    )
    first = result.diagnostics[0]
    assert first.rule == "DM101"
    assert first.location is not None and (first.location.element, first.location.line) == ("generat", 2)
    assert first.remediation is not None and "Did you mean <generate>?" in first.remediation
    assert result.diagnostics[-1].code is IssueCode.PARSER_INVALID_CHILD


def test_a_forbidden_dtd_still_reports_the_parser_refusal_only(tmp_path: Path) -> None:
    result = _lint(tmp_path, '<!DOCTYPE setup [<!ENTITY x "y">]><setup rngSeed="1"/>')
    assert [item.code for item in result.diagnostics] == [IssueCode.PARSER_DESCRIPTOR_INVALID_XML]


def test_invalid_type_lists_the_valid_types_in_allowed_values_and_remediation(tmp_path: Path) -> None:
    result = _lint(
        tmp_path,
        '<setup rngSeed="1"><generate name="rows" count="2" target="CSV">'
        '<key name="id" type="integer"/></generate></setup>',
    )
    dm105 = next(item for item in result.diagnostics if item.rule == "DM105")
    assert dm105.allowed_values == ("binary", "bool", "decimal", "float", "int", "string")
    assert (
        dm105.remediation is not None and "Use one of: binary, bool, decimal, float, int, string." in dm105.remediation
    )
    assert "integer" not in dm105.remediation  # the written value is never repeated


@pytest.mark.parametrize("values", ["'PPL', 'CPL'", "PPL,CPL"])
def test_quoted_or_bare_comma_separated_values_stay_valid(tmp_path: Path, values: str) -> None:
    """Negative controls for the DM105 values check: a CE literal and the bare-name spelling both parse."""
    result = _lint(
        tmp_path,
        f'<setup rngSeed="1"><generate name="rows" count="2"><key name="k" values="{values}"/></generate></setup>',
    )
    assert not any(item.rule == "DM105" for item in result.diagnostics)


def test_values_property_reference_is_not_rejected_as_a_literal(tmp_path: Path) -> None:
    (tmp_path / "choices.properties").write_text("choices='A','B'\n", encoding="utf-8")
    result = _lint(
        tmp_path,
        '<setup rngSeed="1"><include uri="choices.properties"/><generate name="rows" count="2">'
        '<key name="k" values="{choices}"/></generate></setup>',
    )
    assert result.ok, result.diagnostics
    assert not any(item.rule == "DM105" for item in result.diagnostics)


@pytest.mark.parametrize("values", ["PPL, CPL", ""])
def test_invalid_values_literal_fails_lint_before_build(tmp_path: Path, values: str) -> None:
    # Behavior change (#485): before, lint reported only DM303 and accepted `values="PPL, CPL"`, which Build then
    # rejected as "Allowed values are not valid CE literal values.". Lint now reports DM105 with the literal fix.
    # The empty literal is the empty-class boundary of the same parser call.
    result = _lint(
        tmp_path,
        f'<setup rngSeed="1"><generate name="rows" count="2"><key name="k" values="{values}"/></generate></setup>',
    )
    finding = next(item for item in result.diagnostics if item.rule == "DM105")
    assert finding.severity == "error"
    assert finding.message == "An attribute value is outside the vocabulary derived for its element context."
    assert finding.remediation == (
        "Choose a value exposed by the element model and central constraint facts. "
        "Write values as quoted Python literals, for example values=\"'A', 'B'\" or values=\"[1, 2]\"."
    )
    assert finding.location is not None and (finding.location.element, finding.location.attribute) == ("key", "values")


@pytest.mark.parametrize("tag", ["table", "record", "data"])
def test_an_unrelated_element_name_gets_the_known_elements_not_a_wrong_suggestion(tmp_path: Path, tag: str) -> None:
    result = _lint(
        tmp_path,
        f'<setup rngSeed="1"><generate name="rows" count="2"><{tag} name="x"/></generate></setup>',
    )

    first = next(item for item in result.diagnostics if item.rule == "DM101")
    assert first.remediation is not None
    assert "Did you mean" not in first.remediation and "Known elements:" in first.remediation


@pytest.mark.parametrize("tag", ["key", "id", "element", "variable"])
@pytest.mark.parametrize(
    ("values", "weights", "invalid"),
    [
        ("A,B", "0,1", False),
        ("1,1", "1", True),
        ("1", "2", False),
        ("1,2", "", True),
        ("'a,b',None", "2,3", False),
        ("1,2", "1e308,1e308", True),
    ],
)
def test_inline_weights_follow_the_parsed_choices(
    tmp_path: Path, tag: str, values: str, weights: str, invalid: bool
) -> None:
    field = f'<{tag} name="k" values="{values}" weights="{weights}"/>'
    if tag == "element":
        field = f'<key name="parent" constant="x">{field}</key>'
    result = _lint(tmp_path, f'<setup rngSeed="1"><generate name="rows" count="2">{field}</generate></setup>')
    if invalid:
        finding = next(d for d in result.diagnostics if d.rule == "DM105")
        assert finding.location and (finding.location.element, finding.location.attribute) == (tag, "weights")
    else:
        assert result.ok, result.diagnostics


def test_inline_weight_property_is_deferred_to_dsl_resolution(tmp_path: Path) -> None:
    (tmp_path / "weights.properties").write_text("dist.weights=0,1\n", encoding="utf-8")
    result = _lint(
        tmp_path,
        '<setup rngSeed="1"><include uri="weights.properties"/><generate name="rows" count="2">'
        '<key name="k" values="A,B" weights="{dist.weights}"/></generate></setup>',
    )
    assert result.ok, result.diagnostics
