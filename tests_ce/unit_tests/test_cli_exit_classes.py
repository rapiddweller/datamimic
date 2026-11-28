# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.
"""Exit class of every CLI failure path is named at the call site, not decided by an omitted argument (#713).

The classes are the documented ones: 0 succeeds, 1 an operation fails, 2 an invalid argument or option
value is found before any work.
"""

import inspect
from pathlib import Path

import pytest
from typer.testing import CliRunner

from datamimic_ce.interfaces.cli import presenter, runtime
from datamimic_ce.interfaces.cli._app import app

runner = CliRunner()


def _descriptor(tmp_path: Path) -> str:
    path = tmp_path / "datamimic.xml"
    path.write_text("<setup/>", encoding="utf-8")
    return str(path)


def test_exit_class_constants_are_the_documented_numbers() -> None:
    assert (presenter.EXIT_OK, presenter.EXIT_FAILED, presenter.EXIT_USAGE, presenter.EXIT_READY_WITH_GAPS) == (
        0,
        1,
        2,
        3,
    )


def test_fail_has_no_default_exit_class() -> None:
    # Negative control: before #713 an omitted `code` silently meant usage error 2. Omission must now be a TypeError.
    assert inspect.signature(presenter.fail).parameters["code"].default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        presenter.fail("boom")  # type: ignore[call-arg]


def test_emit_authoring_has_no_default_exit_class() -> None:
    assert inspect.signature(presenter.emit_authoring).parameters["exit_code"].default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        presenter.emit_authoring({"ok": True}, presenter.CliOutputFormat.JSON)  # type: ignore[call-arg]


@pytest.mark.parametrize("code", [presenter.EXIT_FAILED, presenter.EXIT_USAGE])
def test_fail_exits_with_the_given_class(code: int) -> None:
    with pytest.raises(presenter.typer.Exit) as caught:
        presenter.fail("boom", code=code)
    assert caught.value.exit_code == code


def test_init_invalid_name_is_usage(tmp_path: Path) -> None:
    result = runner.invoke(app, ["init", "bad name!", "--target", str(tmp_path)])
    assert result.exit_code == presenter.EXIT_USAGE


def test_init_existing_directory_is_failure(tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    assert runner.invoke(app, ["init", "p", "--target", str(tmp_path)]).exit_code == presenter.EXIT_FAILED


def test_init_target_is_a_file_is_failure(tmp_path: Path) -> None:
    (tmp_path / "p").write_text("x", encoding="utf-8")
    result = runner.invoke(app, ["init", "p", "--target", str(tmp_path), "--force"])
    assert result.exit_code == presenter.EXIT_FAILED


def test_init_create_error_is_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(runtime, "create_project_structure", refuse)
    assert runner.invoke(app, ["init", "p", "--target", str(tmp_path)]).exit_code == presenter.EXIT_FAILED


def test_demo_info_unknown_is_failure() -> None:
    assert runner.invoke(app, ["demo", "info", "no-such-demo"]).exit_code == presenter.EXIT_FAILED


def test_demo_info_unreadable_metadata_is_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "info.toml").write_text("projectName = [1]", encoding="utf-8")
    monkeypatch.setattr(runtime, "demo_root", lambda: tmp_path)
    assert runner.invoke(app, ["demo", "info", "broken"]).exit_code == presenter.EXIT_FAILED


@pytest.mark.parametrize(
    "arguments",
    [["--all"], [], ["no-such-demo"]],
    ids=["all-without-target", "no-name", "unknown-name"],
)
def test_demo_create_refusals_are_failure(arguments: list[str]) -> None:
    assert runner.invoke(app, ["demo", "create", *arguments]).exit_code == presenter.EXIT_FAILED


@pytest.mark.parametrize(
    "options",
    [
        ["--param", "oops"],
        ["--param", "a=1", "--param", "a=2"],
        ["--param-env", "a=1x-bad"],
        ["--param-env", "a=DATAMIMIC_I713_UNSET_VARIABLE"],
        ["--platform-configs", "{not json"],
        ["--platform-configs", "[1]"],
    ],
    ids=[
        "malformed-param",
        "duplicate",
        "invalid-env-name",
        "env-unset",
        "platform-json-invalid",
        "platform-not-object",
    ],
)
def test_run_invalid_option_values_are_usage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    monkeypatch.delenv("DATAMIMIC_I713_UNSET_VARIABLE", raising=False)
    assert runner.invoke(app, ["run", _descriptor(tmp_path), *options]).exit_code == presenter.EXIT_USAGE


def test_run_missing_descriptor_is_failure(tmp_path: Path) -> None:
    assert runner.invoke(app, ["run", str(tmp_path / "absent.xml")]).exit_code == presenter.EXIT_FAILED


def test_run_user_error_is_failure(tmp_path: Path) -> None:
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_text("<setup", encoding="utf-8")
    assert runner.invoke(app, ["run", str(descriptor)]).exit_code == presenter.EXIT_FAILED


@pytest.mark.parametrize("arguments", [["version"], ["info"], ["demo", "list"]])
def test_informational_commands_succeed(arguments: list[str]) -> None:
    assert runner.invoke(app, arguments).exit_code == presenter.EXIT_OK


@pytest.mark.parametrize("arguments", [["version"], ["schema"], ["capabilities"]])
def test_authoring_read_commands_succeed(arguments: list[str]) -> None:
    # These three used to rely on the `exit_code=0` default of emit_authoring.
    assert runner.invoke(app, ["authoring", *arguments]).exit_code == presenter.EXIT_OK
