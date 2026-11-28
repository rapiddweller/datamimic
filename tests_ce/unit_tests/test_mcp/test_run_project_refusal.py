# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The run_project refusal lists each required effect, names the exact option and agrees with its structured field."""

import json
import shutil
from pathlib import Path

import pytest

fastmcp_client = pytest.importorskip("fastmcp.client")
Client = fastmcp_client.Client

from typer.testing import CliRunner  # noqa: E402

from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

UNIT = Path(__file__).parents[1]
SCENARIOS = Path(__file__).parents[2] / "scenarios"
LIB_FILE = "lib/helpers.scr.py"
EXECUTE = '<execute uri="lib/helpers.scr.py"/>'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_project(tmp_path: Path, case: str) -> Path:
    """lib: only a project-local Python file. external: only a database target. both: the two together."""
    root = tmp_path / case
    if case == "lib":
        shutil.copytree(SCENARIOS / "s20_library_names", root)
        return root
    shutil.copytree(UNIT / "test_authoring" / "project_run" / "warehouse", root)
    if case == "both":
        (root / "lib").mkdir()
        shutil.copy(SCENARIOS / "s20_library_names" / LIB_FILE, root / LIB_FILE)
        entry = root / "datamimic.xml"
        entry.write_text(entry.read_text(encoding="utf-8").replace("<database", f"{EXECUTE}\n    <database", 1))
    return root


def disagreement(result: dict[str, object]) -> str | None:
    """None when the remediation names every required effect and both options; else what is missing."""
    effects = result["required_side_effects"]
    assert isinstance(effects, list) and effects
    remediation = result["diagnostics"][0]["remediation"]  # type: ignore[index]
    for effect in effects:
        if effect["name"] not in remediation:
            return f"{effect['name']} is not named"
    for option in ("--allow-side-effects", "allow_side_effects"):
        if option not in remediation:
            return f"{option} is not named"
    if "listed targets" in remediation:
        return "points at targets that are not listed"
    return None


EXPECTED = {
    "lib": {("execute", LIB_FILE)},
    "external": {("database", "db"), ("target", "db")},
    "both": {("execute", LIB_FILE), ("database", "db"), ("target", "db")},
}


@pytest.mark.parametrize("case", ["lib", "external", "both"])
def test_cli_refusal_lists_the_effects_and_names_the_option(tmp_path: Path, case: str) -> None:
    root = make_project(tmp_path, case)
    refused = CliRunner().invoke(app, ["authoring", "run-project", str(root)])
    assert refused.exit_code == 1, refused.stdout
    result = json.loads(refused.stdout)
    assert result["not_run_reason"] == "side_effects_not_allowed"
    assert {(item["kind"], item["name"]) for item in result["required_side_effects"]} == EXPECTED[case]
    assert disagreement(result) is None, result["diagnostics"][0]["remediation"]
    assert not (root / "output").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["lib", "external", "both"])
async def test_mcp_refusal_agrees_with_the_cli(anyio_backend: str, tmp_path: Path, case: str) -> None:
    root = make_project(tmp_path, case)
    cli = json.loads(CliRunner().invoke(app, ["authoring", "run-project", str(root)]).stdout)
    async with Client(create_server(workspace_root=tmp_path)) as client:
        reply = await client.call_tool("datamimic_run_project", {"project": str(root)})
    result = json.loads(reply.content[0].text)
    assert result["not_run_reason"] == "side_effects_not_allowed"
    assert result["required_side_effects"] == cli["required_side_effects"]
    assert result["diagnostics"][0]["remediation"] == cli["diagnostics"][0]["remediation"]
    assert disagreement(result) is None


def test_the_agreement_check_fails_when_an_effect_is_missing_from_the_text(tmp_path: Path) -> None:
    """Negative control: a remediation that drops a listed effect or the CLI option is reported."""
    root = make_project(tmp_path, "both")
    result = json.loads(CliRunner().invoke(app, ["authoring", "run-project", str(root)]).stdout)
    assert disagreement(result) is None
    diagnostic = result["diagnostics"][0]
    diagnostic["remediation"] = diagnostic["remediation"].replace(LIB_FILE, "the file")
    assert disagreement(result) == f"{LIB_FILE} is not named"
    diagnostic["remediation"] = "Ask the user to confirm the listed targets, then call again with allow_side_effects true."
    assert disagreement(result) is not None


def test_the_named_option_lets_the_lib_project_run(tmp_path: Path) -> None:
    root = make_project(tmp_path, "lib")
    allowed = CliRunner().invoke(app, ["authoring", "run-project", str(root), "--allow-side-effects"])
    assert allowed.exit_code == 0, allowed.stdout
    result = json.loads(allowed.stdout)
    assert result["outcome"] == "completed" and result["required_side_effects"] == []
