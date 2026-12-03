"""Measure the read-only school acceptance probes against an MCP stdio server."""

import argparse
import asyncio
import json
from pathlib import Path
from time import perf_counter

from fastmcp import Client
from fastmcp.client.transports import StdioTransport


async def replay(server: Path, project: Path, product: str, field: str, *, saved_lint: bool) -> dict:
    calls = []
    transport = StdioTransport(command=str(server.resolve()), args=["--transport", "stdio"])
    start = perf_counter()
    async with Client(transport, timeout=30, init_timeout=30) as client:

        async def call(tool: str, **arguments):
            started = perf_counter()
            result = await client.call_tool(tool, arguments)
            body = result.content[0].text
            calls.append(
                {
                    "tool": tool,
                    "elapsed_seconds": round(perf_counter() - started, 4),
                    "request_bytes": len(json.dumps(arguments, ensure_ascii=False).encode()),
                    "response_bytes": len(body.encode()),
                }
            )
            return json.loads(body)

        version = await call("datamimic_version")
        products = 0
        offset = 0
        while offset is not None:
            page = await call("datamimic_model_overview", project=str(project), limit=50, offset=offset)
            if page["outcome"] == "rejected":
                raise RuntimeError("The server rejected the project inventory")
            products += len(page["products"])
            next_offset = page["next_offset"]
            if next_offset is not None and next_offset <= offset:
                raise RuntimeError("The inventory cursor did not advance")
            offset = next_offset

        detail = await call("datamimic_model_overview", project=str(project), product=product)
        reference = await call("datamimic_field_references", project=str(project), product=product, field_path=[field])
        lint = await call("datamimic_lint", project=str(project)) if saved_lint else None
        build = await call("datamimic_build", project=str(project))

    declaration = reference.get("declaration") or {}
    return {
        "server_version": version,
        "elapsed_seconds": round(perf_counter() - start, 4),
        "mcp_calls": len(calls),
        "request_bytes": sum(call["request_bytes"] for call in calls),
        "response_bytes": sum(call["response_bytes"] for call in calls),
        "agent_tokens": None,
        "human_interventions_during_replay": 0,
        "results": {
            "product_declarations": products,
            "focused_declarations": len(detail.get("products", [])),
            "declared_focus_relationships": len(detail.get("relationships", [])),
            "field_outcome": reference.get("outcome"),
            "field_location": declaration.get("location"),
            "saved_lint": {
                "ok": lint["ok"],
                "include_analysis_complete": lint["include_analysis_complete"],
                "diagnostics": len(lint["diagnostics"]),
            }
            if lint is not None
            else None,
            "build_outcome": build.get("outcome"),
            "build_codes": [diagnostic.get("code") for diagnostic in build.get("diagnostics", [])],
        },
        "calls": calls,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", type=Path, default=Path(".venv/bin/datamimic-mcp"))
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--product", default="t_gebaeude")
    parser.add_argument("--field", default="kuerzel")
    parser.add_argument("--saved-lint", action="store_true", help="Run the saved-descriptor lint capability.")
    args = parser.parse_args()
    result = asyncio.run(
        replay(args.server, args.project.resolve(), args.product, args.field, saved_lint=args.saved_lint)
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
