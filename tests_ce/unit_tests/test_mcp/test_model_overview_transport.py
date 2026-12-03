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


@pytest.mark.anyio
async def test_large_overview_recovers_with_pages_and_product_focus(tmp_path: Path, anyio_backend: str) -> None:
    names = [f"product_{i:03d}" for i in range(600)]
    xml = "<setup>\n" + "\n".join(f'<generate name="{name}" count="1"/>' for name in names) + "\n</setup>"
    (tmp_path / "datamimic.xml").write_text(xml, encoding="utf-8")
    async with Client(create_server()) as client:
        with pytest.raises(ToolError, match="result_too_large") as error:
            await client.call_tool("datamimic_model_overview", {"project": str(tmp_path)})
        assert "limit=50" in str(error.value) and "offset=next_offset" in str(error.value)
        discovered = []
        offset = 0
        while True:
            args = {"project": str(tmp_path), "limit": 50, "offset": offset}
            response = await client.call_tool("datamimic_model_overview", args)
            payload = json.loads(response.content[0].text)
            cli = CliRunner().invoke(
                app, ["authoring", "model-overview", str(tmp_path), "--limit", "50", "--offset", str(offset)]
            )
            assert cli.exit_code == 0
            assert json.loads(cli.stdout) == payload
            discovered.extend(item["name"] for item in payload["products"])
            if payload["next_offset"] is None:
                break
            assert payload["next_offset"] > offset
            offset = payload["next_offset"]
        assert discovered == names
        focused = await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), "product": names[-1]})
        cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), "--product", names[-1]])
        assert json.loads(cli.stdout) == json.loads(focused.content[0].text)
        assert [p["name"] for p in json.loads(cli.stdout)["products"]] == [names[-1]]


@pytest.mark.anyio
@pytest.mark.parametrize("option,value", [("limit", 0), ("limit", 101), ("offset", -1)])
async def test_invalid_page_bounds_are_rejected_by_both_transports(
    tmp_path: Path, anyio_backend: str, option: str, value: int
) -> None:
    cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), f"--{option}", str(value)])
    assert cli.exit_code == 2
    async with Client(create_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), option: value})


@pytest.mark.anyio
@pytest.mark.parametrize("options", [["--offset", "1"], ["--product", "rows", "--limit", "1"]])
async def test_invalid_page_combinations_share_core_rejection(
    tmp_path: Path, anyio_backend: str, options: list[str]
) -> None:
    arguments = dict(zip((option[2:] for option in options[::2]), options[1::2], strict=True))
    arguments.update({key: int(arguments[key]) for key in ("limit", "offset") if key in arguments})
    cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), *options])
    async with Client(create_server()) as client:
        response = await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), **arguments})
    assert cli.exit_code == 1
    assert json.loads(cli.stdout) == json.loads(response.content[0].text)
    assert json.loads(cli.stdout)["outcome"] == "rejected"
