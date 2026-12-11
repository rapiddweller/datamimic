# DATAMIMIC
# Copyright (c) 2023-2026 Rapiddweller Asia Co., Ltd.
# This software is licensed under the MIT License. See LICENSE.

"""CLI, MCP and the published schema agree on field-reference results."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

Client = pytest.importorskip("fastmcp.client").Client
from fastmcp.exceptions import ToolError  # noqa: E402

from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("missing", [False, True])
async def test_transport_parity_and_schema(tmp_path: Path, missing: bool, anyio_backend: str) -> None:
    if not missing:
        (tmp_path / "datamimic.xml").write_text(
            '<setup><generate name="rows" count="1"><key name="id"/></generate></setup>', encoding="utf-8"
        )
    cli = CliRunner().invoke(
        app, ["authoring", "field-references", str(tmp_path), "--product", "rows", "--field-path", "id"]
    )
    async with Client(create_server()) as client:
        response = await client.call_tool(
            "datamimic_field_references", {"project": str(tmp_path), "product": "rows", "field_path": ["id"]}
        )
        schema = await client.call_tool("datamimic_schema", {"name": "field_references_result_v1"})
    payload = json.loads(cli.stdout)
    assert payload == json.loads(response.content[0].text)
    Draft202012Validator(json.loads(schema.content[0].text)).validate(payload)
    assert cli.exit_code == (1 if payload["outcome"] == "rejected" else 0)
    assert (payload["outcome"] == "rejected") is missing


@pytest.mark.anyio
async def test_transports_preserve_locations_pointers_and_uncertainty(tmp_path: Path, anyio_backend: str) -> None:
    xml = (
        '<setup>\n<generate name="rows" count="1">\n'
        '<nestedKey name="größen" type="list" count="1"><key name="id" constant="one"/></nestedKey>\n'
        '<key name="other" generator="CtxGen(context=context)"/>\n'
        "</generate>\n</setup>\n"
    )
    (tmp_path / "datamimic.xml").write_text(xml, encoding="utf-8")
    (tmp_path / "acceptance").mkdir()
    acceptance = {
        "version": "5.0",
        "expectations": [
            {
                "kind": "exact_count",
                "subject": {"kind": "product", "product": "rows", "list_field": "größen"},
                "count": 1,
            }
        ],
    }
    (tmp_path / "acceptance/build.json").write_text(json.dumps(acceptance), encoding="utf-8")
    cli = CliRunner().invoke(
        app, ["authoring", "field-references", str(tmp_path), "--product", "rows", "--field-path", "größen"]
    )
    async with Client(create_server()) as client:
        result = await client.call_tool(
            "datamimic_field_references", {"project": str(tmp_path), "product": "rows", "field_path": ["größen"]}
        )
    payload = json.loads(cli.stdout)
    assert cli.exit_code == 0
    assert payload == json.loads(result.content[0].text)
    assert payload["outcome"] == "partial"
    location = payload["declaration"]["location"]
    assert location == {"file": "datamimic.xml", "line": 3}
    assert (
        'name="größen"' in (tmp_path / location["file"]).read_text(encoding="utf-8").splitlines()[location["line"] - 1]
    )
    assert [reference["pointer"] for reference in payload["references"]] == ["/expectations/0/subject/list_field"]
    assert any(
        diagnostic["code"] == "opaque_expression" and diagnostic["location"] == {"file": "datamimic.xml", "line": 4}
        for diagnostic in payload["diagnostics"]
    )


@pytest.mark.anyio
@pytest.mark.parametrize("field_path", [[], [""], [42]])
async def test_mcp_rejects_invalid_paths(tmp_path: Path, field_path: list, anyio_backend: str) -> None:
    async with Client(create_server()) as client:
        with pytest.raises(ToolError):
            await client.call_tool(
                "datamimic_field_references", {"project": str(tmp_path), "product": "rows", "field_path": field_path}
            )


def test_cli_rejects_empty_segment(tmp_path: Path) -> None:
    result = CliRunner().invoke(
        app, ["authoring", "field-references", str(tmp_path), "--product", "rows", "--field-path", ""]
    )
    assert result.exit_code == 2


@pytest.mark.anyio
async def test_oversized_references_point_to_cli(
    tmp_path: Path, anyio_backend: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datamimic_ce.interfaces.mcp.server as server

    monkeypatch.setattr(server, "MAX_RESULT_CHARACTERS", 10)
    async with Client(create_server()) as client:
        with pytest.raises(ToolError, match="result_too_large") as error:
            await client.call_tool(
                "datamimic_field_references", {"project": str(tmp_path), "product": "rows", "field_path": ["id"]}
            )
    assert "datamimic authoring field-references" in str(error.value)
    assert "same arguments" in str(error.value)
