"""Bounded descriptor changes through the shared CLI and MCP use case."""

import asyncio
import json
import os
from hashlib import sha256
from pathlib import Path

import pytest
from typer.testing import CliRunner

Client = pytest.importorskip("fastmcp.client").Client

from fastmcp import Context  # noqa: E402

from datamimic_ce.interfaces.cli import app  # noqa: E402
from datamimic_ce.interfaces.mcp.server import create_server  # noqa: E402

pytestmark = pytest.mark.anyio
ORIGINAL = b'<setup rngSeed="42">\r\n<!-- keep -->\r\n<generate name="rows" count="1"/>\r\n</setup>\r\n'


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(autouse=True)
def stdio_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Context, "transport", property(lambda _: "stdio"))


def payload(result):
    return json.loads(result.content[0].text)


async def test_descriptor_excerpt_is_opt_in_and_matches_cli(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_bytes(ORIGINAL)
    async with Client(create_server()) as default:
        assert "datamimic_read_descriptor" not in {tool.name for tool in await default.list_tools()}
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        excerpt = payload(
            await client.call_tool(
                "datamimic_read_descriptor", {"project": str(tmp_path), "start_line": 2, "limit": 13}
            )
        )
        assert excerpt["text"] == "<!-- keep -->"
        assert excerpt["next_offset"] == excerpt["offset"] + 13
        cli = CliRunner().invoke(
            app, ["authoring", "read-descriptor", str(tmp_path), "--start-line", "2", "--limit", "13"]
        )
        assert cli.exit_code == 0
        assert json.loads(cli.stdout) == excerpt


@pytest.mark.skipif(os.name != "posix", reason="atomic descriptor editing currently uses POSIX directory handles")
async def test_descriptor_edit_preserves_unaffected_bytes_and_rejects_stale_revision(tmp_path: Path) -> None:
    descriptor = tmp_path / "datamimic.xml"
    descriptor.write_bytes(ORIGINAL)
    project = {"project": str(tmp_path)}
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        excerpt = payload(await client.call_tool("datamimic_read_descriptor", project))
        arguments = {
            **project,
            "descriptor_path": "datamimic.xml",
            "request": {"revision": excerpt["revision"], "before": 'count="1"', "after": 'count="2"'},
        }
        invalid = {**arguments, "request": {**arguments["request"], "after": 'count="'}}
        assert payload(await client.call_tool("datamimic_edit_descriptor", invalid))["outcome"] == "rejected"
        assert descriptor.read_bytes() == ORIGINAL
        results = await asyncio.gather(
            client.call_tool("datamimic_edit_descriptor", arguments),
            client.call_tool("datamimic_edit_descriptor", arguments),
        )
        assert sorted(payload(result)["outcome"] for result in results) == ["conflict", "updated"]
        assert descriptor.read_bytes() == ORIGINAL.replace(b'count="1"', b'count="2"')
        assert sorted(path.name for path in tmp_path.iterdir()) == ["datamimic.xml"]


@pytest.mark.skipif(os.name != "posix", reason="symlink fixture")
async def test_descriptor_edit_refuses_link_even_when_its_target_is_inside(tmp_path: Path) -> None:
    original = tmp_path / "original.xml"
    original.write_bytes(ORIGINAL)
    (tmp_path / "datamimic.xml").symlink_to(original)
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        base = {"project": str(tmp_path), "descriptor_path": "datamimic.xml"}
        excerpt = payload(await client.call_tool("datamimic_read_descriptor", base))
        assert excerpt["outcome"] == "rejected" and excerpt["text"] is None
        data_file = tmp_path / "other.json"
        data_file.write_text('{"private":"not authored XML"}')
        (tmp_path / "alias.xml").symlink_to(data_file)
        alias = payload(await client.call_tool("datamimic_read_descriptor", {**base, "descriptor_path": "alias.xml"}))
        assert alias["outcome"] == "rejected" and alias["text"] is None
        edit = payload(
            await client.call_tool(
                "datamimic_edit_descriptor",
                {
                    **base,
                    "request": {"revision": sha256(ORIGINAL).hexdigest(), "before": 'count="1"', "after": 'count="2"'},
                },
            )
        )
        assert edit["outcome"] == "rejected"
        assert original.read_bytes() == ORIGINAL
        assert (tmp_path / "datamimic.xml").is_symlink()


async def test_opted_in_factory_still_refuses_network_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Context, "transport", property(lambda _: "sse"))
    (tmp_path / "datamimic.xml").write_bytes(ORIGINAL)
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        excerpt = payload(await client.call_tool("datamimic_read_descriptor", {"project": str(tmp_path)}))
    assert excerpt["outcome"] == "rejected"
    assert excerpt["text"] is None


@pytest.mark.skipif(os.name != "posix", reason="atomic project file editing currently requires POSIX")
async def test_acceptance_edit_uses_build_contract_and_rejects_other_json(tmp_path: Path) -> None:
    acceptance = tmp_path / "acceptance"
    acceptance.mkdir()
    contract = acceptance / "build.json"
    contract.write_bytes(b'{"version":"5.0","max_count":20}')
    (acceptance / "unrelated.json").write_bytes(contract.read_bytes())
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        base = {"project": str(tmp_path), "descriptor_path": "acceptance/build.json"}
        original = payload(await client.call_tool("datamimic_read_descriptor", base))
        assert original["outcome"] == "read"
        for replacement, outcome in (('"max_count":0', "rejected"), ('"max_count":21', "updated")):
            result = payload(
                await client.call_tool(
                    "datamimic_edit_descriptor",
                    {
                        **base,
                        "request": {"revision": original["revision"], "before": '"max_count":20', "after": replacement},
                    },
                )
            )
            assert result["outcome"] == outcome
            if outcome == "rejected":
                assert result["diagnostics"]
                assert contract.read_bytes() == original["text"].encode()
        rejected = payload(
            await client.call_tool(
                "datamimic_read_descriptor", {**base, "descriptor_path": "acceptance/unrelated.json"}
            )
        )
        assert rejected["outcome"] == "rejected"
    assert contract.read_bytes() == b'{"version":"5.0","max_count":21}'


@pytest.mark.skipif(os.name != "posix", reason="atomic descriptor creation uses POSIX directory handles")
async def test_descriptor_creation_is_exclusive_contained_and_validated(tmp_path: Path) -> None:
    (tmp_path / "datamimic.xml").write_bytes(ORIGINAL)
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (tmp_path / "alias").symlink_to(outside, target_is_directory=True)
    async with Client(create_server(workspace_root=tmp_path, enable_descriptor_editing=True)) as client:
        args = {
            "project": str(tmp_path),
            "descriptor_path": "steps/catalog.xml",
            "text": '<setup><generate name="titles" count="12"/></setup>',
        }
        invalid = payload(await client.call_tool("datamimic_create_descriptor", {**args, "text": "<setup>"}))
        assert invalid["outcome"] == "rejected"
        assert not (tmp_path / "steps").exists()
        results = await asyncio.gather(*(client.call_tool("datamimic_create_descriptor", args) for _ in range(2)))
        assert sorted(payload(result)["outcome"] for result in results) == ["conflict", "created"]
        assert (tmp_path / "steps/catalog.xml").read_text() == args["text"]
        for path in ("../escape.xml", "alias/escape.xml", "steps/catalog.xml"):
            result = payload(await client.call_tool("datamimic_create_descriptor", {**args, "descriptor_path": path}))
            assert result["outcome"] in {"rejected", "conflict"}
        assert not (outside / "escape.xml").exists()
