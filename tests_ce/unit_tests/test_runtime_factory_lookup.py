import logging
from pathlib import Path

import pytest

from datamimic_ce.engine.dsl.api import GenerateStatement, SetupStatement, find_generate_statement_by_name
from datamimic_ce.engine.dsl.model.flow.branches.if_model import IfModel
from datamimic_ce.engine.dsl.model.generation.generate_model import GenerateModel
from datamimic_ce.engine.dsl.model.setup.setup_model import SetupModel
from datamimic_ce.engine.dsl.statements.flow.branches.condition_statement import ConditionStatement
from datamimic_ce.engine.dsl.statements.flow.branches.if_statement import IfStatement
from datamimic_ce.engine.runtime.contracts import FactoryConfig
from datamimic_ce.engine.runtime.lifecycle.runner import RuntimeRunSession
from datamimic_ce.interfaces.python.factory import DataMimicTestFactory
from datamimic_ce.errors import ErrorCode, IssueCode, TaskConfigError


def _generate(name: str, *, count: str | None = None, target: str | None = None) -> GenerateStatement:
    return GenerateStatement(GenerateModel(name=name, count=count or "1", target=target), None)


def _session_without_initialization() -> RuntimeRunSession:
    return RuntimeRunSession.__new__(RuntimeRunSession)


def test_entity_lookup_returns_matching_statement_and_first_depth_first_duplicate() -> None:
    root = _generate("root")
    first_parent = _generate("first-parent")
    first_match = _generate("selected")
    second_match = _generate("selected")
    root.sub_statements = [first_parent, second_match]
    first_parent.sub_statements = [first_match]

    assert find_generate_statement_by_name(root, "root") is root
    assert find_generate_statement_by_name(root, "selected") is first_match


def test_entity_lookup_does_not_descend_into_non_generate_branches() -> None:
    root = _generate("root")
    condition = ConditionStatement(root)
    branch = IfStatement(IfModel(condition="True"), condition)
    hidden_match = _generate("selected")
    root.sub_statements = [condition]
    condition.sub_statements = [branch]
    branch.sub_statements = [hidden_match]

    assert find_generate_statement_by_name(root, "selected") is None


def test_missing_entity_keeps_factory_error_message() -> None:
    root = SetupStatement(SetupModel())
    root.sub_statements = []

    with pytest.raises(TaskConfigError) as error:
        _session_without_initialization()._validate_xml_model(root, FactoryConfig("missing", 7))

    assert error.value.code is ErrorCode.TASK_CONFIG
    assert error.value.issue_code is IssueCode.TASK_ENTITY_NOT_FOUND
    assert "Entity name 'missing' not found in the XML model" in str(error.value)


@pytest.mark.parametrize("batch", [False, True], ids=["single", "batch"])
def test_public_factory_missing_entity_logs_once(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    batch: bool,
) -> None:
    logger = logging.getLogger("DATAMIMIC")
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    monkeypatch.setattr(logger, "propagate", False)
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup/>\n", encoding="utf-8")
    factory = DataMimicTestFactory(descriptor, "missing")
    caplog.clear()

    with caplog.at_level(logging.ERROR, logger="DATAMIMIC"), pytest.raises(TaskConfigError) as caught:
        if batch:
            factory.create_batch(2)
        else:
            factory.create()

    error = caught.value
    assert type(error) is TaskConfigError
    assert isinstance(error, ValueError)
    assert error.code is ErrorCode.TASK_CONFIG
    assert error.issue_code is IssueCode.TASK_ENTITY_NOT_FOUND
    assert "Entity name 'missing' not found in the XML model" in str(error)
    assert error.__cause__ is None
    assert error.__context__ is None
    assert error.__suppress_context__ is False

    error_records = [
        record for record in caplog.records if record.name == "DATAMIMIC" and record.levelno == logging.ERROR
    ]
    assert len(error_records) == 1
    assert error_records[0].getMessage() == f"Value error: {error}"
    assert error_records[0].exc_info is None


@pytest.mark.parametrize(("target", "expected"), [(None, set()), ("CSV", {"CSV"}), ("CSV,JSON", set())])
def test_factory_overrides_explicit_count_and_only_clears_multiple_targets(target, expected) -> None:
    root = SetupStatement(SetupModel())
    selected = _generate("selected", count="3", target=target)
    root.sub_statements = [selected]

    _session_without_initialization()._validate_xml_model(root, FactoryConfig("selected", 7))

    assert selected.count == "7"
    assert selected.targets == expected


def test_factory_does_not_replace_a_source_sized_count() -> None:
    root = SetupStatement(SetupModel())
    selected = GenerateStatement(GenerateModel(name="selected", source="rows.csv", target="CSV,JSON"), root)
    root.sub_statements = [selected]

    _session_without_initialization()._validate_xml_model(root, FactoryConfig("selected", 7))

    assert selected.declared_count is None
    assert selected.targets == set()
