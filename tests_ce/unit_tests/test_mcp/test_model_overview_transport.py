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
    assert "topology" not in payload  # Preserve the legacy v1 payload for callers that did not opt in.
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
async def test_include_sites_for_seven_same_named_declarations_match_cli(tmp_path: Path, anyio_backend: str) -> None:
    (tmp_path / "datamimic.xml").write_text(
        "<setup>" + "".join(f'<include uri="step{i}.xml"/>' for i in range(7)) + "</setup>", encoding="utf-8"
    )
    for i in range(7):
        (tmp_path / f"step{i}.xml").write_text(
            f'<setup><generate name="outer{i}" count="1"><include uri="child{i}.xml"/></generate></setup>',
            encoding="utf-8",
        )
        (tmp_path / f"child{i}.xml").write_text(
            '<setup><generate name="t_klassen" count="1"/></setup>', encoding="utf-8"
        )
    project = str(tmp_path)
    cli = CliRunner().invoke(app, ["authoring", "model-overview", project, "--product", "t_klassen", "--identify"])
    async with Client(create_server()) as client:
        response = await client.call_tool(
            "datamimic_model_overview", {"project": project, "product": "t_klassen", "identify": True}
        )
    assert cli.exit_code == 0
    payload = json.loads(cli.stdout)
    assert payload == json.loads(response.content[0].text)
    assert len(payload["products"]) == 7
    site_ids = set()
    for i, product in enumerate(payload["products"]):
        assert product["location"]["file"] == f"child{i}.xml"
        (site,) = product["include_sites"]
        assert site["location"]["file"] == f"step{i}.xml"
        assert site["enclosing_product_id"]
        assert product["include_sites_omitted"] == 0
        site_ids.add(site["include_site_id"])
    assert len(site_ids) == 7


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


@pytest.mark.anyio
async def test_compact_topology_matches_cli_and_bounds_large_results(tmp_path: Path, anyio_backend: str) -> None:
    xml = (
        '<setup><memstore id="db"/>'
        + "".join(f'<generate name="p{i % 470}" source="db" target="db" count="${{n}}"/>' for i in range(600))
        + "</setup>"
    )
    (tmp_path / "datamimic.xml").write_text(xml, encoding="utf-8")
    (tmp_path / "acceptance").mkdir()
    roles = [
        dict(product=f"p{i}", field="fk", role=dict(kind="foreign_key", parent_product="parent", parent_field="id"))
        for i in range(30)
    ]
    (tmp_path / "acceptance" / "build.json").write_text(
        json.dumps({"version": "5.0", "product_roles": roles}), encoding="utf-8"
    )
    cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), "--topology"])
    async with Client(create_server()) as client:
        response = await client.call_tool("datamimic_model_overview", {"project": str(tmp_path), "topology": True})
    payload = json.loads(cli.stdout)
    assert cli.exit_code == 0
    assert payload == json.loads(response.content[0].text)
    topology = payload["topology"]
    assert (topology["declaration_count"], topology["named_declaration_count"], topology["distinct_product_count"]) == (
        600,
        600,
        470,
    )
    assert topology["source_categories"] == {"client": 600}
    assert topology["target_categories"] == {"client": 600}
    assert len(topology["declared_links"]) == 20
    assert topology["declared_links_omitted"] == 10
    assert len(payload["diagnostics"]) == 100 and payload["diagnostics_omitted"] > 0
    assert not payload["products"] and not payload["relationships"]


@pytest.mark.anyio
async def test_topology_rejects_pagination_and_product_filter(tmp_path: Path, anyio_backend: str) -> None:
    for options, arguments in [(["--limit", "1"], {"limit": 1}), (["--product", "p"], {"product": "p"})]:
        cli = CliRunner().invoke(app, ["authoring", "model-overview", str(tmp_path), "--topology", *options])
        async with Client(create_server()) as client:
            response = await client.call_tool(
                "datamimic_model_overview", {"project": str(tmp_path), "topology": True, **arguments}
            )
        assert cli.exit_code == 1
        assert json.loads(cli.stdout) == json.loads(response.content[0].text)


@pytest.mark.anyio
async def test_same_line_declarations_and_fields_are_selectable_without_binding_acceptance(
    tmp_path: Path, anyio_backend: str
) -> None:
    project = str(tmp_path)
    entry = tmp_path / "datamimic.xml"
    entry.write_text(
        '<setup><include uri="rooms.xml"/><include uri="rooms.xml"/>'
        '<generate name="rooms" count="1"><key name="id" constant="root"/></generate></setup>',
        encoding="utf-8",
    )
    rooms = tmp_path / "rooms.xml"
    rooms.write_text(
        '<setup><generate name="rooms" count="1"><key name="id" constant="a"/><key name="id" constant="b"/>'
        '</generate><generate name="rooms" count="1"><key name="id" constant="c"/></generate></setup>',
        encoding="utf-8",
    )
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance" / "build.json").write_text(
        '{"version":"5.0","product_roles":[{"product":"rooms","field":"id","role":{"kind":"identifier"}}]}',
        encoding="utf-8",
    )
    async with Client(create_server()) as client:
        listing = await client.call_tool(
            "datamimic_model_overview", {"project": project, "product": "rooms", "identify": True}
        )
        overview = json.loads(listing.content[0].text)
        declarations = overview["products"]
        assert len({item["declaration_id"] for item in declarations}) == 3
        assert {diagnostic["code"] for diagnostic in overview["diagnostics"]} >= {
            "ambiguous_acceptance_product",
            "repeated_include",
        }
        candidate = declarations[1]
        assert candidate["location"] == declarations[2]["location"] == {"file": "rooms.xml", "line": 1}
        first, second = candidate["fields"]
        assert first["field_id"] != second["field_id"]
        args = {
            "project": project,
            "product": "rooms",
            "field_path": ["id"],
            "declaration_id": candidate["declaration_id"],
            "field_id": second["field_id"],
        }
        selected = await client.call_tool("datamimic_field_references", args)
        result = json.loads(selected.content[0].text)
        assert result["outcome"] == "partial"
        assert result["declaration"] == second
        assert result["references"] == []
        cli = CliRunner().invoke(
            app,
            [
                "authoring",
                "field-references",
                project,
                "--product",
                "rooms",
                "--field-path",
                "id",
                "--declaration-id",
                args["declaration_id"],
                "--field-id",
                args["field_id"],
            ],
        )
        assert cli.exit_code == 0
        assert json.loads(cli.stdout) == result

        entry.write_text(entry.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        stale = await client.call_tool("datamimic_field_references", args)
        assert json.loads(stale.content[0].text)["outcome"] == "rejected"


@pytest.mark.anyio
async def test_product_topology_finds_links_omitted_from_initial_view(tmp_path: Path, anyio_backend: str) -> None:
    nested = "".join(
        f'<generate name="parent{i}" count="1"><generate name="child{i}" count="1"/></generate>' for i in range(25)
    )
    (tmp_path / "datamimic.xml").write_text(f"<setup>{nested}</setup>", encoding="utf-8")
    project = str(tmp_path)
    async with Client(create_server()) as client:
        overview = await client.call_tool("datamimic_model_overview", {"project": project, "topology": True})
        topology = json.loads(overview.content[0].text)["topology"]
        assert topology["lexical_nesting_omitted"] == 5
        focused = await client.call_tool(
            "datamimic_model_overview", {"project": project, "topology": True, "topology_product": "child24"}
        )
        result = json.loads(focused.content[0].text)["topology"]
        assert result["lexical_nesting_omitted"] == 0
        assert [link["parent_product"] for link in result["lexical_nesting"]] == ["parent24"]


@pytest.mark.anyio
async def test_client_lookup_lists_producers_and_consumers_without_merging_declarations(
    tmp_path: Path, anyio_backend: str
) -> None:
    (tmp_path / "datamimic.xml").write_text(
        '<setup><memstore id="mem"/><generate name="outer" count="1">'
        '<generate name="rows" count="1" target="mem,CSV(chunk_size=3)"/>'
        '<generate name="rows" count="1" target="mem"/></generate>'
        '<generate name="readback" source="mem" type="rows" target="CSV"/>'
        '<generate name="unrelated" count="1"/></setup>',
        encoding="utf-8",
    )
    project = str(tmp_path)
    args = {"project": project, "client": "mem", "identify": True}
    async with Client(create_server()) as client:
        response = await client.call_tool("datamimic_model_overview", args)
        result = json.loads(response.content[0].text)
        limited = await client.call_tool("datamimic_model_overview", {**args, "limit": 1, "offset": 1})
    cli = CliRunner().invoke(app, ["authoring", "model-overview", project, "--client", "mem", "--identify"])
    assert cli.exit_code == 0
    assert json.loads(cli.stdout) == result
    products = result["products"]
    assert [item["name"] for item in products] == ["rows", "rows", "readback"]
    assert len({item["declaration_id"] for item in products}) == 3
    assert all(any(target["value"] == "mem" for target in item["targets"]) for item in products[:2])
    assert products[-1]["source"] == {"kind": "client", "value": "mem"}
    page = json.loads(limited.content[0].text)
    assert page["products"] == [products[1]] and page["next_offset"] == 2


@pytest.mark.anyio
async def test_target_inventory_preserves_calls_and_exposes_uncertainty(tmp_path: Path, anyio_backend: str) -> None:
    (tmp_path / "acceptance").mkdir()
    (tmp_path / "acceptance/build.json").write_text('{"version":"5.0"}', encoding="utf-8")
    entry = tmp_path / "datamimic.xml"
    entry.write_text(
        '<setup><database id="db" url="sqlite:///test.db"/>'
        '<generate name="a" count="1" target="db.update,JSON(use_ndjson=True, chunk_size=1),db.update"/>'
        '<generate name="b" count="1" target="db.update()"/>'
        '<generate name="c" count="1" target="db.unrecognized"/>'
        '<generate name="d" count="1" target="${route}"/>'
        '<generate name="e" count="1" target="db.update(1)"/>'
        '<generate name="f" count="1" target="db.update(id=1, id=2)"/></setup>',
        encoding="utf-8",
    )
    project = str(tmp_path)
    async with Client(create_server()) as client:
        response = await client.call_tool("datamimic_model_overview", {"project": project, "client": "db"})
    cli = CliRunner().invoke(app, ["authoring", "model-overview", project, "--client", "db"])
    assert cli.exit_code == 0
    result = json.loads(cli.stdout)
    assert result == json.loads(response.content[0].text)
    assert [row["name"] for row in result["products"]] == ["a", "b"]
    assert [item["value"] for item in result["products"][0]["targets"]] == ["db", "JSON", "db"]
    assert result["outcome"] == "partial"
    assert [d["code"] for d in result["diagnostics"]] == ["dynamic_declaration"] * 4
    summary = CliRunner().invoke(app, ["authoring", "model-overview", project, "--topology"])
    assert json.loads(summary.stdout)["topology"]["target_categories"] == {
        "client": 3,
        "exporter": 1,
        "unknown": 3,
        "dynamic": 1,
    }
    assert not (tmp_path / "test.db").exists()
