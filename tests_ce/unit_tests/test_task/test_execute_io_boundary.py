from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from datamimic_ce.engine.dsl.model.flow.commands.execute_model import ExecuteModel
from datamimic_ce.engine.dsl.statements.flow.commands.execute_statement import ExecuteStatement
from datamimic_ce.engine.io.api import open_sources
from datamimic_ce.engine.runtime.tasks.flow.commands.execute_task import ExecuteTask
from datamimic_ce.errors import TaskConfigError


@pytest.mark.parametrize("target, missing_key", [("missing", "missing"), (None, None)])
def test_sql_execute_interpolates_before_missing_client_lookup(target, missing_key, monkeypatch) -> None:
    sources = open_sources("test", lambda _name: None, {})
    operations = Mock()
    operations.evaluate.return_value = "SELECT 9"
    operations.attach_mock(Mock(wraps=sources.find_client), "find_client")
    monkeypatch.setattr(sources, "find_client", operations.find_client)
    context = SimpleNamespace(
        root=SimpleNamespace(sources=sources),
        evaluate_python_expression=operations.evaluate,
    )
    statement = ExecuteStatement(
        ExecuteModel.model_construct(target=target),
        exec_type="sql",
        code="SELECT {value}",
    )

    with pytest.raises(TaskConfigError) as raised:
        ExecuteTask(statement).execute(context)

    assert raised.value.issue_code.value == "I823"
    assert raised.value.__cause__.args == (missing_key,)
    expected_calls = [call.evaluate("f'''SELECT {value}'''", text_from_data=True)]
    if target is not None:
        expected_calls.append(call.find_client(target))
    assert operations.mock_calls == expected_calls
