# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

import sys
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from datamimic_ce.engine.runtime.contracts import RunRequest
from datamimic_ce.interfaces.cli import app, runtime

DESCRIPTOR = Path(__file__).resolve().parents[2] / "scenarios/s19_script_scope/datamimic.xml"


def test_platform_configs_help_explains_the_value() -> None:
    run = typer.main.get_command(app).commands["run"]
    option = next(param for param in run.params if param.name == "platform_configs")
    assert option.help == "JSON object of platform settings"


def test_bounded_run_help_explains_limit_and_acceptance() -> None:
    # Read the declared help: Rich wraps the rendered panel by terminal width.
    command = typer.main.get_command(app).commands["authoring"].commands["run"]
    declared = " ".join((command.help or "").split())
    assert "without reading acceptance/build.json" in declared
    assert "default --max-count is 10" in declared


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, {}),
        ("{}", {}),
        ('{"memory_limit_mb": null}', {"memory_limit_mb": None}),
        ('{"memory_limit_mb": 0}', {"memory_limit_mb": 0}),
        ('{"memory_limit_mb": 512}', {"memory_limit_mb": 512}),
        ('{"memory_limit_mb": 0.5, "extra": {"k": 1}}', {"memory_limit_mb": 0.5, "extra": {"k": 1}}),
    ],
)
def test_platform_configs_objects_and_omission(
    monkeypatch: pytest.MonkeyPatch, value: str | None, expected: dict[str, object]
) -> None:
    requests: list[RunRequest] = []
    monkeypatch.setattr(runtime, "run", requests.append)
    arguments = ["run", str(DESCRIPTOR)]
    if value is not None:
        arguments.extend(["--platform-configs", value])

    result = CliRunner().invoke(app, arguments)

    assert result.exit_code == 0, result.output
    assert len(requests) == 1
    assert requests[0].platform_configs is not None
    assert requests[0].platform_configs.root == expected


@pytest.mark.parametrize("value", ['"private-text"', '""', "true", "false", "-1", "[]", "{}", "1e400", "NaN"])
def test_invalid_memory_limit_fails_before_run(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    requests: list[RunRequest] = []
    monkeypatch.setattr(runtime, "run", requests.append)
    settings = '{"memory_limit_mb": ' + value + "}"

    result = CliRunner().invoke(app, ["run", str(DESCRIPTOR), "--platform-configs", settings])

    assert result.exit_code == 2
    assert "--platform-configs" in result.stderr and "memory_limit_mb" in result.stderr
    assert "private-text" not in result.output
    assert not requests


def test_platform_memory_limit_above_float_range_fails_before_file_check(tmp_path: Path) -> None:
    settings = '{"memory_limit_mb": ' + str(int(sys.float_info.max) + 1) + "}"
    result = CliRunner().invoke(app, ["run", str(tmp_path / "missing.xml"), "--platform-configs", settings])

    assert result.exit_code == 2
    assert "memory_limit_mb" in result.stderr


@pytest.mark.parametrize("value", ["[1]", "[]", '"bad"', "null", "0", "true"])
def test_non_object_platform_configs_fail_before_run(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    requests: list[RunRequest] = []
    monkeypatch.setattr(runtime, "run", requests.append)

    result = CliRunner().invoke(app, ["run", str(DESCRIPTOR), "--platform-configs", value])

    assert result.exit_code == 2
    assert "Error: --platform-configs must be a JSON object" in result.output
    assert "Traceback" not in result.output
    assert not requests


def test_platform_integer_beyond_decoder_limit_is_a_usage_error(tmp_path: Path) -> None:
    limit = sys.get_int_max_str_digits()
    if not limit:
        pytest.skip("Python integer digit limit is disabled")
    settings = '{"memory_limit_mb": ' + "1" * (limit + 1) + "}"
    result = CliRunner().invoke(app, ["run", str(tmp_path / "missing.xml"), "--platform-configs", settings])

    assert result.exit_code == 2
    assert "Invalid platform configuration JSON" in result.stderr


@pytest.mark.parametrize("value", ["{", ""])
def test_invalid_json_fails_before_run(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    requests: list[RunRequest] = []
    monkeypatch.setattr(runtime, "run", requests.append)

    result = CliRunner().invoke(app, ["run", str(DESCRIPTOR), "--platform-configs", value])

    assert result.exit_code == 2
    assert "Error: Invalid platform configuration JSON:" in result.output
    assert "Traceback" not in result.output
    assert not requests


def test_invalid_option_precedes_missing_descriptor(tmp_path: Path) -> None:
    result = CliRunner().invoke(app, ["run", str(tmp_path / "missing.xml"), "--platform-configs", "{"])

    assert result.exit_code == 2
    assert "Invalid platform configuration JSON" in result.stderr


@pytest.mark.parametrize(
    "target",
    [
        pytest.param(lambda tmp: tmp / "missing.xml", id="missing-file"),
        pytest.param(lambda tmp: tmp, id="directory-not-file"),
    ],
)
def test_missing_descriptor_is_an_operation_failure(tmp_path: Path, target) -> None:
    result = CliRunner().invoke(app, ["run", str(target(tmp_path))])

    assert result.exit_code == 1
    assert result.stderr.startswith("Error: [E011/I609] ")
    assert "not found" in result.stderr
