"""MCP exports."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from iterate_harness.mcp.client import McpClientManager, McpServerNotConnectedError
    from iterate_harness.mcp.inventory import (
        McpCallError,
        UnknownMcpServerError,
        build_mcp_inventory,
        call_mcp_tool,
        load_mcp_runtime_configs,
        probe_mcp_server,
        probe_mcp_servers,
        read_mcp_resource,
        render_mcp_inventory,
    )
    from iterate_harness.mcp.types import (
        McpConnectionStatus,
        McpHttpServerConfig,
        McpJsonConfig,
        McpResourceInfo,
        McpServerConfig,
        McpStdioServerConfig,
        McpToolInfo,
        McpWebSocketServerConfig,
    )

__all__ = [
    "McpCallError",
    "McpClientManager",
    "McpConnectionStatus",
    "McpHttpServerConfig",
    "McpJsonConfig",
    "McpResourceInfo",
    "McpServerConfig",
    "McpServerNotConnectedError",
    "McpStdioServerConfig",
    "McpToolInfo",
    "McpWebSocketServerConfig",
    "UnknownMcpServerError",
    "build_mcp_inventory",
    "call_mcp_tool",
    "load_mcp_server_configs",
    "load_mcp_runtime_configs",
    "probe_mcp_server",
    "probe_mcp_servers",
    "read_mcp_resource",
    "render_mcp_inventory",
]


def __getattr__(name: str) -> object:
    if name == "McpClientManager":
        from iterate_harness.mcp.client import McpClientManager

        return McpClientManager
    if name == "McpServerNotConnectedError":
        from iterate_harness.mcp.client import McpServerNotConnectedError

        return McpServerNotConnectedError
    if name == "load_mcp_server_configs":
        from iterate_harness.mcp.config import load_mcp_server_configs

        return load_mcp_server_configs
    if name in {
        "McpCallError",
        "UnknownMcpServerError",
        "build_mcp_inventory",
        "call_mcp_tool",
        "load_mcp_runtime_configs",
        "probe_mcp_server",
        "probe_mcp_servers",
        "read_mcp_resource",
        "render_mcp_inventory",
    }:
        from iterate_harness.mcp import inventory

        return getattr(inventory, name)
    if name in {
        "McpConnectionStatus",
        "McpHttpServerConfig",
        "McpJsonConfig",
        "McpResourceInfo",
        "McpServerConfig",
        "McpStdioServerConfig",
        "McpToolInfo",
        "McpWebSocketServerConfig",
    }:
        from iterate_harness.mcp.types import (
            McpConnectionStatus,
            McpHttpServerConfig,
            McpJsonConfig,
            McpResourceInfo,
            McpServerConfig,
            McpStdioServerConfig,
            McpToolInfo,
            McpWebSocketServerConfig,
        )

        return {
            "McpConnectionStatus": McpConnectionStatus,
            "McpHttpServerConfig": McpHttpServerConfig,
            "McpJsonConfig": McpJsonConfig,
            "McpResourceInfo": McpResourceInfo,
            "McpServerConfig": McpServerConfig,
            "McpStdioServerConfig": McpStdioServerConfig,
            "McpToolInfo": McpToolInfo,
            "McpWebSocketServerConfig": McpWebSocketServerConfig,
        }[name]
    raise AttributeError(name)
