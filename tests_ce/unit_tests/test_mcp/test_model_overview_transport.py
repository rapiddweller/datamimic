# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""The two transports expose the same read-only overview result."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

fastmcp_client = pytest.importorskip("fastmcp.client")
Client = fastmcp_client.Client

from fastmcp.exceptions import ToolError  # noqa: E402

from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

DESCRIPTOR = Path(__file__).resolve().parents[2] / "scenarios" / "s01_flat_seeded" / "datamimic.xml"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("missing", [False, True])
async def test_cli_and_mcp_return_the_same_result(tmp_path: Path, missing: bool, anyio_backend: str) -> None:
    if not missing:
        (tmp_path / "datamimic.xml").write_text(DESCRIPTOR.read_text(encoding="utf-8"), encoding="utf-8")
    cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path)])
    async with Client(create_server()) as client:
        mcp = await client.call_tool("datamimic_model_overview", {"project": str(tmp_path)})
    payload = json.loads(cli.stdout)
    assert payload == json.loads(mcp.content[0].text)
    assert payload["schema_version"] == "1"
    assert cli.exit_code == (1 if payload["outcome"] == "rejected" else 0)
    assert (payload["outcome"] == "rejected") is missing


@pytest.mark.anyio
async def test_product_filter_and_partial_exit_match(tmp_path: Path, anyio_backend: str) -> None:
    (tmp_path / "datamimic.xml").write_text(DESCRIPTOR.read_text(encoding="utf-8"), encoding="utf-8")
    cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), "--product", "devices"])
    async with Client(create_server()) as client:
        response = await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), "product": "devices"})
    payload = json.loads(cli.stdout)
    assert payload == json.loads(response.content[0].text)
    assert payload["outcome"] == "partial"  # acceptance/build.json is absent
    assert cli.exit_code == 0
    assert payload["products"][0]["fields"]


@pytest.mark.anyio
async def test_mcp_overview_rejects_non_string_product(tmp_path: Path, anyio_backend: str) -> None:
    async with Client(create_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), "product": 42})
