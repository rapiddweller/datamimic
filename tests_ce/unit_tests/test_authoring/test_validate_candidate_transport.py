# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""CLI, MCP and the application return the same read-only candidate validation."""

import json
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

fastmcp_client = pytest.importorskip("fastmcp.client")
Client = fastmcp_client.Client

from datamimic_ce.authoring import create_authoring_application  # noqa: E402
from datamimic_ce.authoring.contracts import CandidateFileEdit  # noqa: E402
from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

BUILDING_ROOMS = Path(__file__).parent / "fixtures" / "building_rooms"
ROOMS = "model/rooms.xml"
ACCEPTANCE = "acceptance/build.json"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _snapshot(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _renamed_edits() -> list[dict[str, str]]:
    rooms = (BUILDING_ROOMS / ROOMS).read_text()
    acceptance = (BUILDING_ROOMS / ACCEPTANCE).read_text()
    return [
        {
            "path": ROOMS,
            "content": rooms.replace("building_code", "building_id"),
            "expected_revision": sha256(rooms.encode()).hexdigest(),
        },
        {"path": ACCEPTANCE, "content": acceptance.replace("building_code", "building_id")},
    ]


async def _transports(
    tmp_path: Path, project: Path, edits: list[dict[str, str]], extra_cli: list[str], extra_mcp: dict
) -> tuple[dict, dict, int]:
    edits_file = tmp_path / "edits.json"
    edits_file.write_text(json.dumps(edits))
    cli = CliRunner().invoke(app, ["authoring", "validate-candidate", str(project), str(edits_file), *extra_cli])
    async with Client(create_server()) as client:
        mcp = await client.call_tool(
            "datamimic_validate_candidate", {"project": str(project), "edits": edits, **extra_mcp}
        )
    return json.loads(cli.stdout), json.loads(mcp.content[0].text), cli.exit_code


@pytest.mark.anyio
async def test_valid_combined_edit_is_ready_on_every_surface(tmp_path: Path, anyio_backend: str) -> None:
    edits = _renamed_edits()
    before = _snapshot(BUILDING_ROOMS)
    cli, mcp, exit_code = await _transports(
        tmp_path, BUILDING_ROOMS, edits, ["--product", "rooms", "--identify"], {"product": "rooms", "identify": True}
    )
    direct = create_authoring_application(workspace_root=BUILDING_ROOMS).validate_candidate(
        [CandidateFileEdit.model_validate(edit) for edit in edits], product="rooms", identify=True
    )
    assert cli == mcp == json.loads(direct.model_dump_json())
    assert cli["outcome"] == "ready"
    assert exit_code == 0
    assert _snapshot(BUILDING_ROOMS) == before


@pytest.mark.anyio
async def test_acceptance_only_edit_is_rejected_on_every_surface(tmp_path: Path, anyio_backend: str) -> None:
    edits = _renamed_edits()[1:]
    before = _snapshot(BUILDING_ROOMS)
    cli, mcp, exit_code = await _transports(tmp_path, BUILDING_ROOMS, edits, [], {})
    direct = create_authoring_application(workspace_root=BUILDING_ROOMS).validate_candidate(
        [CandidateFileEdit.model_validate(edit) for edit in edits]
    )
    assert cli == mcp == json.loads(direct.model_dump_json())
    assert cli["outcome"] == "rejected"
    assert exit_code == 1
    assert _snapshot(BUILDING_ROOMS) == before


@pytest.mark.anyio
async def test_project_without_a_descriptor_is_rejected_on_both_transports(tmp_path: Path, anyio_backend: str) -> None:
    project = tmp_path / "empty"
    project.mkdir()
    cli, mcp, exit_code = await _transports(tmp_path, project, [], [], {})
    assert cli == mcp
    assert cli["outcome"] == "rejected"
    assert exit_code == 1


def test_malformed_edits_input_is_rejected_with_exit_one(tmp_path: Path) -> None:
    edits_file = tmp_path / "edits.json"
    edits_file.write_text('{"path": "x"}')
    cli = CliRunner().invoke(app, ["authoring", "validate-candidate", str(BUILDING_ROOMS), str(edits_file)])
    assert cli.exit_code == 1
    assert json.loads(cli.stdout)["diagnostics"][0]["code"] == "input"
