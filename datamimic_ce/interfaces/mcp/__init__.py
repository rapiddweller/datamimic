"""Public entrypoints for the MCP integration."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .server import create_server, mount_mcp

__all__ = ["create_server", "mount_mcp"]


def __getattr__(name: str) -> object:
    # The server module imports the optional fastmcp extra, so an export loads it on first use only.
    if name in __all__:
        from . import server

        return {"create_server": server.create_server, "mount_mcp": server.mount_mcp}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
