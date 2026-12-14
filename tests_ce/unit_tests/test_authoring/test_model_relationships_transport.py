# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The two transports expose the same read-only relationship result."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

fastmcp_client = pytest.importorskip("fastmcp.client")
Client = fastmcp_client.Client

from fastmcp.exceptions import ToolError  # noqa: E402

from datamimic_ce.authoring import create_authoring_application  # noqa: E402
from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

BUILDING_ROOMS = Path(__file__).parent / "fixtures" / "building_rooms"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("cli_extra", "mcp_extra"),
    [
        ([], {}),
        (["--product", "rooms", "--identify"], {"product": "rooms", "identify": True}),
    ],
)
async def test_cli_and_mcp_return_the_application_result(
    cli_extra: list[str], mcp_extra: dict, anyio_backend: str
) -> None:
    cli = CliRunner().invoke(app, ["authoring", "model-relationships", str(BUILDING_ROOMS), *cli_extra])
    async with Client(create_server()) as client:
        mcp = await client.call_tool("datamimic_model_relationships", {"project": str(BUILDING_ROOMS), **mcp_extra})
    payload = json.loads(cli.stdout)
    assert payload == json.loads(mcp.content[0].text)
    expected = create_authoring_application(workspace_root=BUILDING_ROOMS).inspect_relationships(
        product=mcp_extra.get("product"), identify=mcp_extra.get("identify", False)
    )
    assert payload == json.loads(expected.model_dump_json())
    assert payload["outcome"] in {"ready", "partial"}
    assert payload["relationships"]
    assert cli.exit_code == 0


@pytest.mark.anyio
async def test_missing_project_is_rejected_on_both_transports(tmp_path: Path, anyio_backend: str) -> None:
    cli = CliRunner().invoke(app, ["authoring", "model-relationships", str(tmp_path)])
    async with Client(create_server()) as client:
        mcp = await client.call_tool("datamimic_model_relationships", {"project": str(tmp_path)})
    payload = json.loads(cli.stdout)
    assert payload == json.loads(mcp.content[0].text)
    assert payload["outcome"] == "rejected"
    assert cli.exit_code == 1


@pytest.mark.anyio
async def test_mcp_rejects_a_non_string_product(anyio_backend: str) -> None:
    async with Client(create_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("datamimic_model_relationships", {"project": str(BUILDING_ROOMS), "product": 5})
