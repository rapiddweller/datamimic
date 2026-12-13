import logging
import subprocess
import sys
from argparse import Namespace
from decimal import Decimal
from pathlib import Path
from typing import Literal, get_type_hints

import pytest

from datamimic_ce.engine.dsl.parsers.document.descriptor_parser import DescriptorParser
from datamimic_ce.engine.dsl.statements.setup.setup_statement import SetupStatement
from datamimic_ce.engine.io.exporters.diagnostics.test_result_exporter import TestResultExporter
from datamimic_ce.engine.runtime import api as runtime_api
from datamimic_ce.engine.runtime import contracts as runtime_contracts
from datamimic_ce.engine.runtime.contexts.products import TotalRowBudget
from datamimic_ce.engine.runtime.contracts import (
    FactoryConfig,
    PlatformConfiguration,
    RunRequest,
    RunResult,
    RunSession,
)
from datamimic_ce.engine.runtime.lifecycle import runner
from datamimic_ce.engine.runtime.lifecycle.config import get_settings
from datamimic_ce.engine.runtime.lifecycle.runner import RuntimeRunSession
from datamimic_ce.errors import OperationError
from datamimic_ce.interfaces.cli import runtime as cli_runtime
from datamimic_ce.interfaces.python.data_mimic_test import DataMimicTest
from datamimic_ce.interfaces.python.datamimic import DataMimic
from datamimic_ce.interfaces.python.factory import DataMimicTestFactory


def test_runtime_properties_wrapper_is_removed() -> None:
    assert not hasattr(runtime_contracts, "PlatformProperties")


def test_runtime_property_loader_has_native_return_annotation() -> None:
    assert get_type_hints(runtime_api.load_descriptor_properties)["return"] == dict[str, str]


def test_run_request_has_native_property_map_annotation() -> None:
    native_properties = dict[str, str] | dict[str, object] | None
    assert get_type_hints(DataMimic.__init__)["platform_props"] == native_properties
    assert get_type_hints(RunRequest)["platform_props"] == native_properties


def test_run_request_has_integer_log_level_and_no_transport_args() -> None:
    assert get_type_hints(RunRequest)["log_level"] is int
    assert get_type_hints(RunRequest)["total_row_limit"] == int | None
    assert get_type_hints(runtime_api.SetupContext.__init__)["total_row_limit"] == int | None
    assert get_type_hints(runtime_api.SetupContext.total_row_budget.fget)["return"] == TotalRowBudget | None
    assert RunRequest.__dataclass_fields__["log_level"].default == logging.INFO
    assert "args" not in RunRequest.__dataclass_fields__


def test_capture_surfaces_annotate_native_rows_with_existing_optionality() -> None:
    expected_capture = dict[str, list[object]] | None

    assert get_type_hints(TestResultExporter.get_result)["return"] == dict[str, list[object]]
    assert get_type_hints(RunResult)["captured"] == expected_capture
    assert get_type_hints(RunSession.capture_test_result)["return"] == expected_capture
    assert get_type_hints(RuntimeRunSession.capture_test_result)["return"] == expected_capture
    assert get_type_hints(DataMimicTest.capture_result)["return"] == expected_capture
    assert get_type_hints(DataMimic.capture_test_result)["return"] == expected_capture
    assert get_type_hints(DataMimicTestFactory.create)["return"] is object
    assert get_type_hints(DataMimicTestFactory.create_batch)["return"] == list[object]


class SessionStub:
    def __init__(self, captured: dict[str, list[object]] | None = None) -> None:
        self.executed = False
        self.captured = captured

    def execute(self) -> RunResult:
        self.executed = True
        return RunResult(self.captured)

    def capture_test_result(self) -> dict[str, list[object]] | None:
        return self.captured


def test_runtime_session_exposes_live_native_capture_before_and_after_execution(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))

    captured_before = session.capture_test_result()

    assert type(captured_before) is dict
    assert captured_before == {}
    result = session.execute()
    assert result.captured is captured_before
    assert session.capture_test_result() is captured_before


def test_runtime_transforms_entry_and_includes_at_their_own_parse_sites(tmp_path: Path) -> None:
    entry = tmp_path / "entry.xml"
    entry.write_text('<setup><include uri="step.xml"/><include uri="step.xml"/></setup>', encoding="utf-8")
    (tmp_path / "step.xml").write_text("<setup/>", encoding="utf-8")
    roots: list[SetupStatement] = []
    steps: list[SetupStatement] = []
    session = runner.create_run_session(
        RunRequest(
            descriptor_path=entry, statement_transformer=roots.append, included_statement_transformer=steps.append
        )
    )
    assert not roots and not steps
    session.execute()
    assert len(roots) == 1
    assert len(roots[0].sub_statements) == 2
    assert len(steps) == 2
    assert steps[0] is not steps[1]
    assert all(not step.sub_statements for step in steps)


def test_runtime_session_captures_named_empty_product(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="empty" count="0"><key name="id" constant="1"/></generate></setup>',
        encoding="utf-8",
    )
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))
    captured = session.capture_test_result()

    assert type(captured) is dict
    assert captured == {}
    assert session.execute().captured is captured
    assert captured == {"empty": []}
    assert session.capture_test_result() is captured


def test_runtime_session_rejects_repeat_execution_and_keeps_prior_rows(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="rows" count="1">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))

    first = session.execute().captured
    assert type(first) is dict
    first_row = first["rows"][0]

    with pytest.raises(OperationError, match="executes once"):
        session.execute()

    assert session.capture_test_result() is first
    assert first["rows"] == [first_row]


def test_runtime_session_preserves_native_row_and_leaf_identity(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="rows" count="1">'
        '<key name="id" constant="1"/>'
        '<key name="amount" type="decimal" min="1" max="1"/>'
        '<nestedKey name="details" type="dict"><key name="label" constant="native"/></nestedKey>'
        '<nestedKey name="items" type="list" count="1"><key name="value" constant="leaf"/></nestedKey>'
        "</generate></setup>",
        encoding="utf-8",
    )
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))

    captured = session.execute().captured
    assert type(captured) is dict
    row = captured["rows"][0]
    details = row["details"]
    items = row["items"]
    amount = row["amount"]
    assert isinstance(amount, Decimal)

    details["label"] = "mutated"
    items[0]["value"] = "mutated"
    again = session.capture_test_result()

    assert again is captured
    assert again["rows"][0] is row
    assert again["rows"][0]["details"] is details
    assert again["rows"][0]["items"] is items
    assert again["rows"][0]["amount"] is amount
    assert again["rows"][0]["details"]["label"] == "mutated"
    assert again["rows"][0]["items"][0]["value"] == "mutated"


def test_runtime_session_captures_explicit_and_lazy_scalar_rows_in_order(tmp_path: Path) -> None:
    explicit_descriptor = tmp_path / "explicit.xml"
    explicit_descriptor.write_text(
        '<setup rngSeed="7"><generate name="rows" count="2" target="TestResultExporter">'
        '<key name="#text" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    explicit_session = runner.create_run_session(RunRequest(descriptor_path=explicit_descriptor, test_mode=True))

    result = explicit_session.execute()
    explicit_capture = explicit_session.capture_test_result()
    explicit_rows = explicit_capture["rows"]

    assert result.captured is explicit_capture
    assert explicit_rows == [1, 2, {"#text": 1}, {"#text": 2}]
    assert explicit_session.capture_test_result()["rows"] is explicit_rows

    lazy_descriptor = tmp_path / "lazy.xml"
    lazy_descriptor.write_text(
        '<setup rngSeed="7"><generate name="rows" count="2">'
        '<key name="#text" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    lazy_session = runner.create_run_session(RunRequest(descriptor_path=lazy_descriptor, test_mode=True))

    lazy_capture = lazy_session.execute().captured
    lazy_rows = lazy_capture["rows"]

    assert lazy_rows == [{"#text": 1}, {"#text": 2}]
    assert lazy_session.capture_test_result() is lazy_capture
    assert lazy_session.capture_test_result()["rows"] is lazy_rows


def test_runtime_session_keeps_nested_text_native_in_lazy_capture(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="7"><generate name="rows" count="1">'
        '<key name="id" constant="1"/>'
        '<nestedKey name="label" type="dict"><key name="#text" constant="inner"/></nestedKey>'
        "</generate></setup>",
        encoding="utf-8",
    )
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))

    captured = session.execute().captured

    assert captured == {"rows": [{"id": "1", "label": {"#text": "inner"}}]}
    row = captured["rows"][0]
    label = row["label"]
    label["#text"] = "changed"
    again = session.capture_test_result()

    assert again is captured
    assert again["rows"][0] is row
    assert again["rows"][0]["label"] is label
    assert again["rows"][0]["label"]["#text"] == "changed"


def test_runtime_session_keeps_capture_disabled_outside_test_mode(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor))

    assert session.execute().captured is None
    try:
        session.capture_test_result()
    except ValueError as error:
        assert str(error) == "Cannot capture test result in non-test mode"
    else:
        raise AssertionError("runtime capture must fail outside test mode")


def test_factory_single_and_batch_keep_capture_identity_and_custom_data_mutable(tmp_path: Path, monkeypatch) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="1"><generate name="entity" count="1">'
        '<key name="id" generator="IncrementGenerator"/></generate></setup>',
        encoding="utf-8",
    )
    sessions: list[RunSession] = []

    def create_session(request: RunRequest) -> RunSession:
        session = runner.create_run_session(request)
        sessions.append(session)
        return session

    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", create_session)
    factory = DataMimicTestFactory(descriptor, "entity")
    labels: list[str] = []
    custom_data: dict[str, object] = {"metadata": {"labels": labels}}

    entity = factory.create(custom_data)
    single_capture = sessions[-1].capture_test_result()
    assert single_capture is not None
    assert entity is single_capture["entity"][0]
    assert isinstance(entity, dict)
    assert entity["metadata"] is custom_data["metadata"]
    entity["metadata"]["labels"].append("single")
    assert labels == ["single"]

    batch = factory.create_batch(2, custom_data)
    batch_capture = sessions[-1].capture_test_result()
    assert batch_capture is not None
    assert batch is batch_capture["entity"]
    assert all(row is captured for row, captured in zip(batch, batch_capture["entity"], strict=True))
    assert len(batch) == 2
    first, second = batch
    assert isinstance(first, dict) and isinstance(second, dict)
    assert first["metadata"] is second["metadata"] is custom_data["metadata"]
    first["metadata"]["labels"].append("batch")
    assert second["metadata"]["labels"] == ["single", "batch"]


@pytest.mark.parametrize("custom_data", [{"extra": True}, {}], ids=["populated", "empty"])
@pytest.mark.parametrize("method", ["create", "create_batch"], ids=["single", "batch"])
@pytest.mark.parametrize("row_kind", ["list", "scalar", "none", "update-capable"])
def test_factory_rejects_native_rows_only_when_overlay_is_supplied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    custom_data: dict[str, object],
    method: str,
    row_kind: str,
) -> None:
    update_calls: list[dict[str, object]] = []

    class UpdateCapable:
        def update(self, _other: dict[str, object]) -> None:
            update_calls.append({"called": True})

    native_row: object = {
        "list": ["native", {"nested": []}],
        "scalar": "native",
        "none": None,
        "update-capable": UpdateCapable(),
    }[row_kind]
    session = SessionStub({"entity": [native_row]})
    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", lambda _request: session)
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    if method == "create":
        assert factory.create() is native_row
    else:
        batch = factory.create_batch(1)
        assert batch == [native_row]
        assert batch[0] is native_row

    with pytest.raises(TypeError) as caught:
        if method == "create":
            factory.create(custom_data)
        else:
            factory.create_batch(1, custom_data)
    assert update_calls == []
    assert type(caught.value) is TypeError
    assert str(caught.value) == "Factory custom_data requires dictionary rows"


def test_factory_overlay_preserves_dict_row_update_override_and_error(tmp_path: Path, monkeypatch) -> None:
    events: list[dict[str, object]] = []

    class Row(dict[str, object]):
        def update(self, *args: object, **kwargs: object) -> None:
            assert not kwargs
            (other,) = args
            assert isinstance(other, dict)
            events.append(self)
            if other.get("fail"):
                raise RuntimeError("row update failed")
            super().update(other)

    row = Row(id=1)
    monkeypatch.setattr(
        "datamimic_ce.interfaces.python.factory.create_run_session",
        lambda _request: SessionStub({"entity": [row]}),
    )
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    assert factory.create({}) is row
    assert events == [row]
    with pytest.raises(RuntimeError, match="^row update failed$"):
        factory.create({"fail": True})
    assert events == [row, row]


def test_factory_batch_overlay_failure_keeps_prior_updates_and_stops_in_order(tmp_path: Path, monkeypatch) -> None:
    class Row(dict[str, object]):
        def update(self, *args: object, **kwargs: object) -> None:
            assert not kwargs
            (other,) = args
            assert isinstance(other, dict)
            if self["id"] == 2:
                raise RuntimeError("second row failed")
            super().update(other)

    first, second, third = Row(id=1), Row(id=2), Row(id=3)
    session = SessionStub({"entity": [first, second, third]})
    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", lambda _request: session)
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    with pytest.raises(RuntimeError, match="^second row failed$"):
        factory.create_batch(3, {"extra": True})

    assert first["extra"] is True
    assert "extra" not in second
    assert "extra" not in third


def test_factory_mixed_batch_overlay_is_sequential_and_keeps_partial_mutation(tmp_path: Path, monkeypatch) -> None:
    first = {"id": 1}
    native = ["not a mapping"]
    last = {"id": 3}
    session = SessionStub({"entity": [first, native, last]})
    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", lambda _request: session)
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    with pytest.raises(TypeError, match="^Factory custom_data requires dictionary rows$"):
        factory.create_batch(3, {"extra": True})

    assert first == {"id": 1, "extra": True}
    assert "id" not in native
    assert last == {"id": 3}


def test_factory_empty_batch_accepts_empty_overlay(tmp_path: Path, monkeypatch) -> None:
    session = SessionStub({"entity": []})
    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", lambda _request: session)
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    assert factory.create_batch(0, {}) == []


@pytest.mark.parametrize(
    ("captured", "count", "method"),
    [
        (None, 1, "create"),
        (None, 1, "create_batch"),
        ({"other": [{"id": 1}]}, 1, "create"),
        ({"other": [{"id": 1}]}, 1, "create_batch"),
        ({"entity": [["native"], ["extra"]]}, 2, "create"),
        ({"entity": [["native"]]}, 2, "create_batch"),
    ],
    ids=[
        "create-capture-disabled",
        "batch-capture-disabled",
        "create-entity-missing",
        "batch-entity-missing",
        "create-count-mismatch",
        "batch-count-mismatch",
    ],
)
def test_factory_capture_and_count_assertions_precede_overlay_guard(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    captured: dict[str, list[object]] | None,
    count: int,
    method: str,
) -> None:
    session = SessionStub(captured)
    monkeypatch.setattr("datamimic_ce.interfaces.python.factory.create_run_session", lambda _request: session)
    factory = DataMimicTestFactory(tmp_path / "unused.xml", "entity")

    with pytest.raises(AssertionError):
        if method == "create":
            factory.create({})
        else:
            factory.create_batch(count, {})


def test_factory_real_xml_target_capture_count_assertion_precedes_overlay(tmp_path: Path) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text(
        '<setup rngSeed="7"><generate name="entity" count="1" target="TestResultExporter">'
        '<key name="id" constant="1"/></generate></setup>',
        encoding="utf-8",
    )
    factory = DataMimicTestFactory(descriptor, "entity")

    with pytest.raises(AssertionError):
        factory.create({})

    optimized = """
import sys

import pytest

from datamimic_ce.interfaces.python.factory import DataMimicTestFactory

factory = DataMimicTestFactory(sys.argv[1], "entity")
with pytest.raises(AssertionError):
    factory.create({})
"""
    subprocess.run([sys.executable, "-O", "-c", optimized, str(descriptor)], check=True)


def test_data_mimic_test_returns_native_capture(monkeypatch) -> None:
    result: dict[str, list[object]] = {"entity": [{"id": 1}]}
    session = SessionStub(result)
    monkeypatch.setattr("datamimic_ce.interfaces.python.data_mimic_test.create_run_session", lambda _request: session)
    test_engine = DataMimicTest(Path("."), "descriptor.xml", capture_test_result=True)

    assert isinstance(test_engine.task_id, str)
    test_engine.test_with_timer()
    assert session.executed
    assert test_engine.capture_result() is result


def test_python_api_uses_runtime_request_and_preserves_factory_config(monkeypatch) -> None:
    captured: list[RunRequest] = []
    result: dict[str, list[object]] = {"entity": [{"id": 1}]}
    session = SessionStub(result)

    def create_run_session(request: RunRequest) -> SessionStub:
        captured.append(request)
        return session

    monkeypatch.setattr("datamimic_ce.interfaces.python.datamimic.create_run_session", create_run_session)

    transformed: list[SetupStatement] = []
    transformer = transformed.append

    factory_config = FactoryConfig("entity", 1, {"id": 1})
    properties: dict[str, object] = {"key": 1}
    configuration = {"config": "value", "memory_limit_mb": int(sys.float_info.max)}
    engine = DataMimic(
        Path("descriptor.xml"),
        task_id="task-1",
        platform_props=properties,
        platform_configs=configuration,
        test_mode=True,
        factory_config=factory_config,
        args=Namespace(log_level="DEBUG"),
        statement_transformer=transformer,
    )

    assert not transformed
    assert captured[0].platform_props is properties
    assert captured == [
        RunRequest(
            descriptor_path=Path("descriptor.xml"),
            task_id="task-1",
            platform_props=properties,
            platform_configs=PlatformConfiguration.model_validate(configuration),
            test_mode=True,
            factory_config=factory_config,
            log_level=logging.DEBUG,
            statement_transformer=transformer,
        )
    ]
    assert captured[0].platform_configs is not None
    assert captured[0].platform_configs.root == configuration
    assert type(captured[0].platform_configs.root["memory_limit_mb"]) is int
    engine.parse_and_execute()
    assert session.executed
    assert engine.capture_test_result() is result


@pytest.mark.parametrize(
    "limit", ["512", -1, True, [], {}, float("inf"), float("nan"), pytest.param(10**400, id="integer-out-of-range")]
)
def test_python_rejects_invalid_memory_limit_before_session(monkeypatch: pytest.MonkeyPatch, limit: object) -> None:
    from pydantic import ValidationError

    requests: list[RunRequest] = []
    monkeypatch.setattr("datamimic_ce.interfaces.python.datamimic.create_run_session", requests.append)
    with pytest.raises(ValidationError) as caught:
        DataMimic(Path("descriptor.xml"), platform_configs={"memory_limit_mb": limit})
    assert caught.value.errors()[0]["loc"][0] == "memory_limit_mb"
    assert not requests


@pytest.mark.parametrize("configuration", [[], "bad", {1: "bad"}])
def test_python_api_rejects_invalid_platform_configs_before_session(monkeypatch, configuration) -> None:
    from pydantic import ValidationError

    requests: list[RunRequest] = []
    monkeypatch.setattr("datamimic_ce.interfaces.python.datamimic.create_run_session", requests.append)
    with pytest.raises(ValidationError):
        DataMimic(Path("descriptor.xml"), platform_configs=configuration)
    assert not requests


@pytest.mark.parametrize(
    ("args", "expected_level", "register_custom_level"),
    [
        (None, logging.INFO, False),
        (Namespace(), logging.INFO, False),
        (Namespace(log_level="unknown-level"), logging.INFO, False),
        (Namespace(log_level=17), logging.INFO, False),
        (Namespace(log_level="debug"), logging.DEBUG, False),
        (Namespace(log_level="notice"), 25, True),
    ],
    ids=["none", "missing", "unknown", "non-string", "lowercase", "custom"],
)
def test_python_api_resolves_transport_log_level_before_real_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: Namespace | None,
    expected_level: int,
    register_custom_level: bool,
) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    observed_levels: list[int] = []
    if register_custom_level:
        monkeypatch.setattr(logging, "_nameToLevel", logging._nameToLevel.copy())
        monkeypatch.setattr(logging, "_levelToName", logging._levelToName.copy())
        logging.addLevelName(expected_level, "NOTICE")

    monkeypatch.setattr(runner, "bootstrap_process_title", lambda: None)
    monkeypatch.setattr(runner, "set_main_process_title", lambda _task_id, _descriptor: None)
    monkeypatch.setattr(runner, "setup_logger", lambda *, level, **_kwargs: observed_levels.append(level))
    monkeypatch.setattr(runner, "log_system_info", lambda: None)
    monkeypatch.setattr(runner, "log_memory_info", lambda _root: None)

    DataMimic(descriptor, args=args)

    assert observed_levels == [expected_level]


@pytest.mark.parametrize("log_level", [logging.NOTSET, 7], ids=["notset", "custom-integer"])
def test_runtime_passes_direct_integer_log_level_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    log_level: int,
) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    observed_levels: list[int] = []
    monkeypatch.setattr(runner, "bootstrap_process_title", lambda: None)
    monkeypatch.setattr(runner, "set_main_process_title", lambda _task_id, _descriptor: None)
    monkeypatch.setattr(runner, "setup_logger", lambda *, level, **_kwargs: observed_levels.append(level))
    monkeypatch.setattr(runner, "log_system_info", lambda: None)
    monkeypatch.setattr(runner, "log_memory_info", lambda _root: None)

    runner.create_run_session(RunRequest(descriptor_path=descriptor, log_level=log_level))

    assert observed_levels == [log_level]


def test_python_api_propagates_unexpected_log_level_conversion_error(monkeypatch) -> None:
    class BrokenNamespace(Namespace):
        @property
        def log_level(self) -> str:
            raise RuntimeError("broken log level")

    monkeypatch.setattr(runner, "bootstrap_process_title", lambda: None)
    monkeypatch.setattr(runner, "set_main_process_title", lambda _task_id, _descriptor: None)
    monkeypatch.setattr(runner, "setup_logger", lambda **_kwargs: None)
    monkeypatch.setattr(runner, "log_system_info", lambda: None)
    monkeypatch.setattr(runner, "log_memory_info", lambda _root: None)

    with pytest.raises(RuntimeError, match="broken log level"):
        DataMimic(Path("descriptor.xml"), args=BrokenNamespace())


def test_data_mimic_test_keeps_disabled_capture_error(monkeypatch) -> None:
    session = SessionStub()
    monkeypatch.setattr("datamimic_ce.interfaces.python.data_mimic_test.create_run_session", lambda _request: session)
    test_engine = DataMimicTest(Path("."), "descriptor.xml")

    try:
        test_engine.capture_result()
    except ValueError as error:
        assert str(error) == "Capturing test result mode is currently disable"
    else:
        raise AssertionError("disabled capture must fail")


def test_runtime_session_uses_current_environment_for_parsing(tmp_path: Path, monkeypatch) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    original_parse = DescriptorParser.parse
    seen_environments: list[str] = []

    def parse_descriptor(
        path: Path,
        properties: dict[str, str] | None,
        environment: Literal["development", "production"],
        *,
        profile_loader: object,
    ) -> SetupStatement:
        seen_environments.append(environment)
        return original_parse(path, properties, environment, profile_loader=profile_loader)

    class SetupTaskStub:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def execute(self) -> None:
            pass

    monkeypatch.setattr(get_settings(), "RUNTIME_ENVIRONMENT", "development")
    monkeypatch.setattr(runner.DescriptorParser, "parse", parse_descriptor)
    monkeypatch.setattr(runner, "SetupTask", SetupTaskStub)
    session = runner.create_run_session(RunRequest(descriptor_path=descriptor, test_mode=True))

    assert session.execute().captured == {}
    assert seen_environments == ["development"]


@pytest.mark.parametrize(
    "property_values",
    [None, {}, {"tenant": "demo"}, {"port": 47017, "nested": [1]}],
    ids=["none", "empty", "populated", "native"],
)
def test_runtime_session_forwards_same_properties_to_parser_and_setup_task(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    property_values: dict[str, str] | dict[str, object] | None,
) -> None:
    descriptor = tmp_path / "descriptor.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    parsed_properties: list[dict[str, str] | dict[str, object] | None] = []
    setup_properties: list[dict[str, str] | dict[str, object] | None] = []
    original_parse = DescriptorParser.parse

    def parse_descriptor(
        path: Path,
        properties: dict[str, str] | dict[str, object] | None,
        environment: Literal["development", "production"],
        *,
        profile_loader: object,
    ) -> SetupStatement:
        parsed_properties.append(properties)
        return original_parse(path, properties, environment, profile_loader=profile_loader)

    class SetupTaskStub:
        def __init__(self, *, properties: dict[str, str] | dict[str, object] | None, **_kwargs: object) -> None:
            setup_properties.append(properties)

        def execute(self) -> None:
            pass

    monkeypatch.setattr(runner.DescriptorParser, "parse", parse_descriptor)
    monkeypatch.setattr(runner, "SetupTask", SetupTaskStub)
    session = runner.create_run_session(
        RunRequest(descriptor_path=descriptor, platform_props=property_values, test_mode=True)
    )

    session.execute()

    assert len(parsed_properties) == len(setup_properties) == 1
    assert parsed_properties[0] is property_values
    assert setup_properties[0] is property_values


def test_load_descriptor_properties_reads_found_file_and_defaults_when_missing(tmp_path: Path) -> None:
    descriptor = tmp_path / "model.xml"
    properties_file = tmp_path / "conf" / "environment.env.properties"
    properties_file.parent.mkdir()
    properties_file.write_text("# ignored\nuser = alice\nurl=https://example.test?a=b\n", encoding="utf-8")

    assert runtime_api.load_descriptor_properties(descriptor) == {
        "user": "alice",
        "url": "https://example.test?a=b",
    }
    assert runtime_api.load_descriptor_properties(tmp_path / "missing" / "model.xml") == {}


def test_load_descriptor_properties_preserves_parser_dictionary_identity(tmp_path: Path, monkeypatch) -> None:
    descriptor = tmp_path / "model.xml"
    properties: dict[str, str] = {"key": "value"}
    paths: list[Path] = []

    def parse(path: Path) -> dict[str, str]:
        paths.append(path)
        return properties

    monkeypatch.setattr(runtime_api, "parse_properties", parse)

    result = runtime_api.load_descriptor_properties(descriptor)

    assert type(result) is dict
    assert result is properties
    assert paths == [tmp_path / "conf" / "environment.env.properties"]


def test_cli_passes_descriptor_properties_through_runtime_adapter(tmp_path: Path, monkeypatch) -> None:
    descriptor = tmp_path / "model.xml"
    descriptor.write_text("<setup />", encoding="utf-8")
    properties_file = tmp_path / "conf" / "environment.env.properties"
    properties_file.parent.mkdir()
    properties_file.write_text("tenant = demo\n", encoding="utf-8")
    requests: list[RunRequest] = []
    monkeypatch.setattr(cli_runtime, "run", requests.append)

    cli_runtime.execute_descriptor(descriptor, '{"mode":"test"}', "task", True)

    assert len(requests) == 1
    assert requests[0].descriptor_path == descriptor.resolve()
    assert requests[0].platform_props == {"tenant": "demo"}
    assert type(requests[0].platform_props) is dict
    assert requests[0].platform_configs is not None
    assert requests[0].platform_configs.root == {"mode": "test"}
