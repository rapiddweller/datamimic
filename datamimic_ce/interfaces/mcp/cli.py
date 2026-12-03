"""Command line interface for serving the FastMCP endpoint.

Typer does not support ``typing.Literal`` for these option types, so explicit
enums define the transport choices at the boundary.
"""

from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from dotenv import load_dotenv

app = typer.Typer(help="Run the DATAMIMIC MCP adapter")

_DEFAULT_HOST = "127.0.0.1"
_DEFAULT_PORT = 8765
_MCP_EXTRA_MISSING = 'datamimic-mcp needs the optional MCP extra: pip install "datamimic-ce[mcp]"'


class Transport(StrEnum):
    """Supported transport mechanisms for FastMCP.

    WHY: Replaces ``Literal['sse', 'stdio']`` to avoid Typer limitations.
    """

    sse = "sse"
    stdio = "stdio"


class LogLevel(StrEnum):
    """Supported log levels for uvicorn.

    WHY: Replaces ``Literal[...]`` to avoid Typer limitations.
    """

    critical = "critical"
    error = "error"
    warning = "warning"
    info = "info"
    debug = "debug"


@app.callback(invoke_without_command=True)
def serve(
    host: Annotated[
        str | None,
        typer.Option(help="Host interface to bind for SSE transport"),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option(help="TCP port to bind for SSE transport"),
    ] = None,
    transport: Annotated[
        Transport,
        typer.Option(
            help="FastMCP transport (sse for network clients, stdio for agent runtimes)",
        ),
    ] = Transport.sse,
    workspace_root: Annotated[
        Path | None,
        typer.Option(
            exists=True,
            file_okay=False,
            resolve_path=True,
            help="Only allow projects inside this directory; default: any project a call names",
        ),
    ] = None,
    enable_descriptor_editing: Annotated[
        bool, typer.Option(help="Allow descriptor inspection and edits over stdio in the given workspace.")
    ] = False,
    enable_output_reading: Annotated[
        bool, typer.Option(help="Allow reading recorded run CSV output over stdio in the given workspace.")
    ] = False,
    log_level: Annotated[
        LogLevel,
        typer.Option(help="Log level when running the SSE server"),
    ] = LogLevel.info,
) -> None:
    """Start the MCP adapter using stdio or SSE transport."""

    try:
        import fastmcp  # noqa: F401
    except ModuleNotFoundError as exc:
        if exc.name != "fastmcp":
            raise
        typer.echo(_MCP_EXTRA_MISSING, err=True)
        raise SystemExit(1) from None
    try:
        import uvicorn
    except ModuleNotFoundError as exc:
        if exc.name != "uvicorn":
            raise
        typer.echo(_MCP_EXTRA_MISSING, err=True)
        raise SystemExit(1) from None

    import datamimic_ce.interfaces.mcp.server as mcp_server

    if enable_descriptor_editing and (transport != Transport.stdio or workspace_root is None):
        raise typer.BadParameter("--enable-descriptor-editing requires stdio and --workspace-root.")
    if enable_output_reading and (transport != Transport.stdio or workspace_root is None):
        raise typer.BadParameter("--enable-output-reading requires stdio and --workspace-root.")
    if transport == Transport.stdio:
        mcp_server.create_server(
            workspace_root=workspace_root,
            enable_unverified_run=True,
            enable_descriptor_editing=enable_descriptor_editing,
            enable_output_reading=enable_output_reading,
        ).run(Transport.stdio.value)
        return

    resolved_host = host if host is not None else os.getenv("DATAMIMIC_MCP_HOST", _DEFAULT_HOST)
    try:
        resolved_port = port if port is not None else int(os.getenv("DATAMIMIC_MCP_PORT", str(_DEFAULT_PORT)))
    except ValueError as exc:
        raise typer.BadParameter("DATAMIMIC_MCP_PORT must be an integer") from exc

    sse_app = mcp_server.build_sse_app(
        mcp_server.create_server(workspace_root=workspace_root), os.getenv("DATAMIMIC_MCP_API_KEY")
    )
    uvicorn.run(
        sse_app,
        host=resolved_host,
        port=resolved_port,
        log_level=log_level.value,
    )


def main() -> None:
    load_dotenv(Path.cwd() / ".env", override=False)
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
