"""Real SSE transport and API-key coverage for the reduced MCP adapter."""

import os
import socket
import subprocess
import sys
import time

import pytest
from httpx2 import HTTPStatusError

fastmcp_client = pytest.importorskip("fastmcp.client")
transports = pytest.importorskip("fastmcp.client.transports")
Client = fastmcp_client.Client
SSETransport = transports.SSETransport


def free_tcp_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
        connection.bind(("127.0.0.1", 0))
        return connection.getsockname()[1]


def spawn_server(port: int, api_key: str | None = None) -> subprocess.Popen[str]:
    environment = dict(os.environ)
    if api_key:
        environment["DATAMIMIC_MCP_API_KEY"] = api_key
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "datamimic_ce.interfaces.mcp.cli",
            "--transport",
            "sse",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            _, stderr = process.communicate()
            raise RuntimeError(f"MCP SSE server exited before listening: {stderr}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return process
        except OSError:
            time.sleep(0.05)
    process.terminate()
    _, stderr = process.communicate(timeout=5)
    raise TimeoutError(f"MCP SSE server did not start: {stderr}")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.mark.anyio
async def test_cli_sse_exact_tools_with_api_key(anyio_backend: str) -> None:
    port = free_tcp_port()
    process = spawn_server(port, "secret")
    try:
        with pytest.raises(HTTPStatusError, match="401"):
            async with Client(SSETransport(f"http://127.0.0.1:{port}/sse")) as client:
                await client.list_tools()
        headers = {"Authorization": "Bearer secret"}
        async with Client(SSETransport(f"http://127.0.0.1:{port}/sse", headers=headers)) as client:
            assert {tool.name for tool in await client.list_tools()} == {
                "datamimic_version",
                "datamimic_schema",
                "datamimic_capabilities",
                "datamimic_capability",
                "datamimic_compile",
                "datamimic_decompile",
                "datamimic_build",
                "datamimic_model_overview",
                "datamimic_field_references",
                "datamimic_field_impact",
                "datamimic_model_relationships",
                "datamimic_validate_candidate",
                "datamimic_lint",
                "datamimic_dry_run",
                "datamimic_run",
                "datamimic_run_project",
                "datamimic_init",
                "datamimic_reference",
            }
    finally:
        process.terminate()
        process.communicate(timeout=5)


@pytest.mark.anyio
async def test_cli_sse_without_api_key_does_not_offer_unverified_run(anyio_backend: str, monkeypatch) -> None:
    monkeypatch.delenv("DATAMIMIC_MCP_API_KEY", raising=False)
    port = free_tcp_port()
    process = spawn_server(port)
    try:
        async with Client(SSETransport(f"http://127.0.0.1:{port}/sse")) as client:
            assert "datamimic_run_project_unverified" not in {tool.name for tool in await client.list_tools()}
    finally:
        process.terminate()
        process.communicate(timeout=5)
