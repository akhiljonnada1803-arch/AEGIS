"""
mcp_client.py — Backwards-compatibility proxy to the modular mcp_client package.
"""

from mcp_client import (
    ConnectionState,
    DynamicToolRegistry,
    MCPClientConfig,
    MCPClientManager,
    MCPConnection,
    MCPConnectionConfig,
    MCPTool,
    ToolPermission,
    redact_sensitive_data,
    sanitize_input_arguments,
)

# Backwards compatibility aliases
DiscoveredTool = MCPTool
MCPServerConfig = MCPConnectionConfig

__all__ = [
    "ConnectionState",
    "DynamicToolRegistry",
    "MCPClientConfig",
    "MCPClientManager",
    "MCPConnection",
    "MCPConnectionConfig",
    "MCPTool",
    "DiscoveredTool",
    "MCPServerConfig",
    "ToolPermission",
    "redact_sensitive_data",
    "sanitize_input_arguments",
]
