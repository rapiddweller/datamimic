import logging
from pathlib import Path

import pytest

from datamimic_ce.engine.dsl.api import (
    ConditionStatement,
    DescriptorParser,
    GenerateStatement,
    IfStatement,
    retrieve_sub_statement_by_fullname,
)
from datamimic_ce.engine.dsl.model.flow.branches.if_model import IfModel
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.io.api import load_connection_profile
from datamimic_ce.errors import ConditionEvaluationError, IssueCode


def _generate(name: str) -> GenerateStatement:
    return GenerateStatement(GenerateModel(name=name, count="1"), None)


def test_conditional_generate_lookup_keeps_executed_branch_semantics() -> None:
    outer = _generate("outer")
    condition = ConditionStatement(outer)
    branch = IfStatement(IfModel(condition="True"), condition)
    inner = GenerateStatement(GenerateModel(name="inner", count="1"), branch)
    outer.sub_statements = [condition]
    branch.sub_statements = [inner]

    assert retrieve_sub_statement_by_fullname(outer, "outer|inner") is None
    condition.add_executed_statement(branch)
    assert retrieve_sub_statement_by_fullname(outer, "outer|inner") is inner


def test_conditional_lookup_uses_the_executed_set_iteration_without_copying() -> None:
    outer = _generate("outer")
    condition = ConditionStatement(outer)
    first = IfStatement(IfModel(condition="True"), condition)
    second = IfStatement(IfModel(condition="True"), condition)
    first_inner = _generate("inner")
    second_inner = _generate("inner")
    outer.sub_statements = [condition]
    first.sub_statements = [first_inner]
    second.sub_statements = [second_inner]

    executed = condition.executed_statements
    condition.add_executed_statement(first)
    condition.add_executed_statement(second)
    condition.add_executed_statement(first)

    assert condition.executed_statements is executed
    assert isinstance(executed, set)
    assert len(executed) == 2
    assert retrieve_sub_statement_by_fullname(outer, "outer|inner") is next(iter(executed)).sub_statements[0]


def test_matching_composite_returns_its_miss_without_searching_later_siblings() -> None:
    outer = _generate("outer")
    decoy = _generate("chosen")
    condition = ConditionStatement(outer)
    branch = IfStatement(IfModel(condition="True"), condition)
    chosen = _generate("chosen")
    target = _generate("target")
    outer.sub_statements = [decoy, condition]
    decoy.sub_statements = []
    branch.sub_statements = [chosen]
    chosen.sub_statements = [target]
    condition.add_executed_statement(branch)

    assert retrieve_sub_statement_by_fullname(outer, "outer|chosen|target") is None

    outer.sub_statements = [condition]
    assert retrieve_sub_statement_by_fullname(outer, "outer|chosen|target") is target


def test_conditional_lookup_recurses_only_through_executed_nested_conditions() -> None:
    outer = _generate("outer")
    condition = ConditionStatement(outer)
    branch = IfStatement(IfModel(condition="True"), condition)
    nested_condition = ConditionStatement(branch)
    nested_branch = IfStatement(IfModel(condition="True"), nested_condition)
    target = _generate("target")
    outer.sub_statements = [condition]
    branch.sub_statements = [nested_condition]
    nested_branch.sub_statements = [target]
    condition.add_executed_statement(branch)

    assert retrieve_sub_statement_by_fullname(outer, "outer|target") is None
    nested_condition.add_executed_statement(nested_branch)
    assert retrieve_sub_statement_by_fullname(outer, "outer|target") is target


def test_conditional_lookup_preserves_missing_execution_and_malformed_path_diagnostics(caplog, monkeypatch) -> None:
    outer = _generate("outer")
    condition = ConditionStatement(outer)
    outer.sub_statements = [condition]
    # A prior engine run installs the operational stderr handler and disables
    # propagation; caplog needs the record to reach its root handler.
    monkeypatch.setattr(logging.getLogger("DATAMIMIC"), "propagate", True)

    with caplog.at_level(logging.ERROR, logger="DATAMIMIC"):
        assert retrieve_sub_statement_by_fullname(outer, "outer|inner") is None

    assert caplog.messages == [
        "Error when retrieve sub statement: Can't retrieve 'None' of `<condition>` "
        "because it didn't execute any element"
    ]
    caplog.clear()

    with caplog.at_level(logging.ERROR, logger="DATAMIMIC"):
        assert retrieve_sub_statement_by_fullname(outer, "unknown") is None

    assert caplog.messages == ["Error when retrieve sub statement by fullname 'unknown': list index out of range"]


def test_declaration_walk_keeps_unexecuted_branches_and_same_named_producers_in_order() -> None:
    from datamimic_ce.engine.dsl.api import ElseStatement, SetupStatement, iter_generate_statements
    from datamimic_ce.engine.dsl.model.setup.setup_model import SetupModel

    setup = SetupStatement(SetupModel())
    setup.sub_statements = []
    assert list(iter_generate_statements(setup)) == []
    outer = _generate("outer")
    setup.sub_statements = [outer]
    condition = ConditionStatement(outer)
    first = IfStatement(IfModel(condition="False"), condition)
    second = ElseStatement(condition)
    left = GenerateStatement(GenerateModel(name="same", count="1"), first)
    right = GenerateStatement(GenerateModel(name="same", count="1"), second)
    last = GenerateStatement(GenerateModel(name="last", count="1"), outer)
    for leaf in (left, right, last):
        leaf.sub_statements = []
    outer.sub_statements = [condition, last]
    condition.sub_statements = [first, second]
    first.sub_statements = [left]
    second.sub_statements = [right]

    expected = [outer, left, right, last]
    assert list(iter_generate_statements(setup)) == expected
    condition.add_executed_statement(second)
    assert list(iter_generate_statements(outer)) == expected
    assert retrieve_sub_statement_by_fullname(outer, "outer|same") is right


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("", IssueCode.CONDITION_IF_MISSING),
        ("<else/>", IssueCode.CONDITION_IF_MISSING),
        ('<if condition="True"/><if condition="True"/>', IssueCode.CONDITION_DUPLICATE_IF),
        ('<if condition="True"/><else/><else/>', IssueCode.CONDITION_ELSE_DUPLICATE),
        ('<if condition="True"/><else/><else-if condition="True"/>', IssueCode.CONDITION_ELSE_AFTER),
    ],
)
def test_invalid_branch_order_is_rejected_before_execution(body: str, code: IssueCode) -> None:
    xml = f'<setup><generate name="orders" count="1"><condition>{body}</condition></generate></setup>'
    with pytest.raises(ConditionEvaluationError) as error:
        DescriptorParser.parse_xml(xml, Path("orders.xml"), None, "production", profile_loader=load_connection_profile)
    assert error.value.issue_code is code
