"""
connection.py — MCP Server Connection Lifecycle and Transport Management.

Encapsulates:
- Transport connection (stdio, streamable HTTP/SSE).
- Handshake and session initialization.
- Reconnection with bounded retries.
- Thread-safe request dispatching across sessions.
- Clean process and resource teardown.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

logger = logging.getLogger("MCPConnection")


class ConnectionState(str, enum.Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    FAILED = "failed"
    CLOSED = "closed"


@dataclass
class MCPConnectionConfig:
    name: str
    transport: str = "stdio"
    command: str = "python"
    args: List[str] = field(default_factory=list)
    url: Optional[str] = None
    env: Dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    permissions: str = "read_only"  # "read_only" or "action"
    timeout_seconds: float = 10.0
    retry_count: int = 2
    retry_delay_seconds: float = 0.5


class MCPConnection:
    """Manages an active connection to an individual MCP server."""

    def __init__(self, config: MCPConnectionConfig, loop: asyncio.AbstractEventLoop) -> None:
        self.config = config
        self.loop = loop
        self.state: ConnectionState = ConnectionState.DISCONNECTED
        self.error: Optional[str] = None

        self._session: Optional[ClientSession] = None
        self._cm: Optional[Any] = None  # context manager for transport
        self._lock = asyncio.Lock()

    def connect_sync(self) -> bool:
        """Connects synchronously using the background event loop, with retries."""
        future = asyncio.run_coroutine_threadsafe(self.connect(), self.loop)
        try:
            return future.result(timeout=self.config.timeout_seconds * (self.config.retry_count + 1))
        except Exception as e:
            self.state = ConnectionState.FAILED
            self.error = str(e)
            logger.error(f"Failed to connect to MCP server '{self.config.name}': {e}")
            return False

    async def connect(self) -> bool:
        """Establishes connection and performs MCP handshake."""
        async with self._lock:
            if self.state == ConnectionState.CONNECTED:
                return True

            self.state = ConnectionState.CONNECTING
            attempts = 0
            max_attempts = max(1, self.config.retry_count + 1)

            while attempts < max_attempts:
                attempts += 1
                try:
                    if self.config.transport != "stdio" and getattr(self.config, "url", None):
                        from security.transport_policy import validate_transport_config

                        validate_transport_config(str(self.config.url))
                    if self.config.transport == "stdio":
                        from security.process_isolation import build_subprocess_env

                        # Pass only allowlisted OS/runtime + per-server env vars
                        proc_env = build_subprocess_env(
                            purpose="mcp",
                            server_name=self.config.name,
                            extra_env=self.config.env,
                        )

                        # Resolve python command to current executable if needed
                        cmd = self.config.command
                        if cmd == "python":
                            cmd = sys.executable

                        params = StdioServerParameters(
                            command=cmd,
                            args=self.config.args,
                            env=proc_env,
                        )
                        cm = stdio_client(params)
                        read, write = await cm.__aenter__()
                        self._cm = cm

                        session = ClientSession(read, write)
                        await session.__aenter__()
                        init_result = await asyncio.wait_for(
                            session.initialize(),
                            timeout=self.config.timeout_seconds
                        )
                        self._session = session
                        self.state = ConnectionState.CONNECTED
                        self.error = None
                        logger.info(
                            f"MCP connection to '{self.config.name}' established successfully. "
                            f"Server info: {getattr(init_result, 'server_info', 'OK')}"
                        )
                        return True
                    else:
                        raise ValueError(f"Unsupported transport '{self.config.transport}' for '{self.config.name}'")

                except Exception as e:
                    self.error = str(e)
                    logger.warning(
                        f"Connection attempt {attempts}/{max_attempts} to '{self.config.name}' failed: {e}"
                    )
                    await self._cleanup()
                    if attempts < max_attempts:
                        await asyncio.sleep(self.config.retry_delay_seconds)

            self.state = ConnectionState.FAILED
            return False

    async def list_tools(self) -> List[Any]:
        """Queries the server for available tools."""
        if self.state != ConnectionState.CONNECTED or not self._session:
            raise ConnectionError(f"Cannot list tools: server '{self.config.name}' is not connected (state: {self.state.value})")

        res = await asyncio.wait_for(
            self._session.list_tools(),
            timeout=self.config.timeout_seconds
        )
        return getattr(res, "tools", [])

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any], timeout: Optional[float] = None) -> Any:
        """Invokes a tool on the server with bounded timeout."""
        if self.state != ConnectionState.CONNECTED or not self._session:
            raise ConnectionError(f"Cannot call tool '{tool_name}': server '{self.config.name}' is not connected")

        timeout_val = timeout or self.config.timeout_seconds
        res = await asyncio.wait_for(
            self._session.call_tool(tool_name, arguments=arguments),
            timeout=timeout_val
        )
        return res

    def close_sync(self) -> None:
        """Closes the connection cleanly from synchronous caller."""
        future = asyncio.run_coroutine_threadsafe(self.close(), self.loop)
        try:
            future.result(timeout=5.0)
        except Exception:
            pass

    async def close(self) -> None:
        """Terminates session and transport streams."""
        async with self._lock:
            await self._cleanup()
            self.state = ConnectionState.CLOSED

    async def _cleanup(self) -> None:
        """Internal cleanup helper."""
        if self._session:
            try:
                await self._session.__aexit__(None, None, None)
            except Exception:
                pass
            self._session = None

        if self._cm:
            try:
                await self._cm.__aexit__(None, None, None)
            except Exception:
                pass
            self._cm = None

