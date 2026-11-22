"""
client.py — High-Level MCP Client Manager & Security Enforcement Gate.

Coordinates:
- Configuration loading (supporting both 'servers' array and 'mcpServers' object schemas).
- Connection establishment and discovery across multiple MCP servers.
- Role-Based Access Control (RBAC) and human approval gating.
- Argument schema validation and payload sanitization.
- Structured audit logging and sensitive credential redaction.
- Non-blocking error handling, timeouts, and graceful fallbacks.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from mcp_client.connection import ConnectionState, MCPConnection, MCPConnectionConfig
from mcp_client.tool_registry import DynamicToolRegistry, MCPTool, ToolPermission

logger = logging.getLogger("MCPClientManager")

DEFAULT_REDACT_KEYS = [
    "api_key",
    "token",
    "password",
    "secret",
    "authorization",
    "credential",
    "access_key",
    "auth",
]

DEFAULT_ACTION_TOOLS = {
    "apply_fix",
    "rollback_deploy",
    "restart_service",
    "revert_config",
    "scale_down",
}


def redact_sensitive_data(obj: Any, redact_keys: Optional[List[str]] = None) -> Any:
    """Recursively redacts sensitive keys matching credentials or tokens."""
    keys_to_match = [k.lower() for k in (redact_keys or DEFAULT_REDACT_KEYS)]

    if isinstance(obj, dict):
        cleaned = {}
        for k, v in obj.items():
            k_lower = str(k).lower()
            if any(target in k_lower for target in keys_to_match):
                cleaned[k] = "***REDACTED***"
            else:
                cleaned[k] = redact_sensitive_data(v, keys_to_match)
        return cleaned
    elif isinstance(obj, list):
        return [redact_sensitive_data(item, keys_to_match) for item in obj]
    elif isinstance(obj, str):
        if re.search(r"bearer\s+[a-zA-Z0-9_\-\.]+", obj, re.IGNORECASE):
            return re.sub(r"(bearer\s+)[a-zA-Z0-9_\-\.]+", r"\1***REDACTED***", obj, flags=re.IGNORECASE)
        return obj
    return obj


def sanitize_input_arguments(arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Validates and sanitizes input arguments passed to MCP tools."""
    if not isinstance(arguments, dict):
        raise ValueError(f"Tool arguments must be a dictionary, got: {type(arguments).__name__}")

    try:
        serialized = json.dumps(arguments)
        if len(serialized) > 65536:
            raise ValueError("Tool arguments payload exceeds maximum size limit of 64KB")
    except (TypeError, ValueError) as e:
        raise ValueError(f"Invalid tool arguments: {e}")

    sanitized = {}
    for k, v in arguments.items():
        if not isinstance(k, str) or not re.match(r"^[a-zA-Z0-9_\-]+$", k):
            raise ValueError(f"Invalid argument key name: {k}")

        if isinstance(v, str):
            clean_str = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", v)
            sanitized[k] = clean_str
        else:
            sanitized[k] = v

    return sanitized


@dataclass
class MCPClientConfig:
    servers: List[MCPConnectionConfig] = field(default_factory=list)
    audit_log_path: str = "mcp_audit.jsonl"
    redact_keys: List[str] = field(default_factory=lambda: list(DEFAULT_REDACT_KEYS))

    @classmethod
    def from_file(cls, path: str | Path) -> MCPClientConfig:
        cfg_path = Path(path)
        if not cfg_path.exists():
            logger.warning(f"MCP config file {cfg_path} not found. Using default empty config.")
            return cls()

        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)

        servers: List[MCPConnectionConfig] = []

        # 1. Format: {"servers": [ {name, transport, command, args, ...} ]}
        if "servers" in data and isinstance(data["servers"], list):
            for s in data["servers"]:
                cmd = os.path.expandvars(s.get("command", "python"))
                if cmd == "python":
                    cmd = sys.executable
                args = [os.path.expandvars(a) for a in s.get("args", [])]
                url = os.path.expandvars(s.get("url", "")) if s.get("url") else None
                env = {k: os.path.expandvars(v) for k, v in s.get("env", {}).items()}

                servers.append(MCPConnectionConfig(
                    name=s.get("name", "unnamed_server"),
                    transport=s.get("transport", "stdio"),
                    command=cmd,
                    args=args,
                    url=url,
                    env=env,
                    enabled=s.get("enabled", True),
                    permissions=s.get("permissions", "read_only"),
                    timeout_seconds=float(s.get("timeout_seconds", 10.0)),
                    retry_count=int(s.get("retry_count", 2)),
                    retry_delay_seconds=float(s.get("retry_delay_seconds", 0.5)),
                ))

        # 2. Format: {"mcpServers": { "name": {command, args, env, ...} }}
        elif "mcpServers" in data and isinstance(data["mcpServers"], dict):
            for name, s in data["mcpServers"].items():
                cmd = os.path.expandvars(s.get("command", "python"))
                if cmd == "python":
                    cmd = sys.executable
                args = [os.path.expandvars(a) for a in s.get("args", [])]
                url = os.path.expandvars(s.get("url", "")) if s.get("url") else None
                env = {k: os.path.expandvars(v) for k, v in s.get("env", {}).items()}

                servers.append(MCPConnectionConfig(
                    name=name,
                    transport=s.get("transport", "stdio"),
                    command=cmd,
                    args=args,
                    url=url,
                    env=env,
                    enabled=s.get("enabled", True),
                    permissions=s.get("permissions", "read_only"),
                    timeout_seconds=float(s.get("timeout_seconds", 10.0)),
                    retry_count=int(s.get("retry_count", 2)),
                    retry_delay_seconds=float(s.get("retry_delay_seconds", 0.5)),
                ))

        return cls(
            servers=servers,
            audit_log_path=data.get("audit_log_path", "mcp_audit.jsonl"),
            redact_keys=data.get("redact_keys", DEFAULT_REDACT_KEYS),
        )


class MCPClientManager:
    """Coordinates multiple MCP connections, tool discovery, and safe execution."""

    def __init__(
        self,
        config: Optional[MCPClientConfig] = None,
        config_path: Optional[str] = None
    ) -> None:
        if config is not None:
            self.config = config
        else:
            resolved_path = config_path or os.environ.get("MCP_CONFIG_PATH", "config/mcp_config.json")
            self.config = MCPClientConfig.from_file(resolved_path)

        self.registry = DynamicToolRegistry()
        self.audit_log_file = Path(self.config.audit_log_path)
        self._audit_lock = threading.Lock()

        # Dedicated background event loop thread
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="MCPEventLoop")
        self._thread.start()

        self._connections: Dict[str, MCPConnection] = {}
        self.execution_history: List[Dict[str, Any]] = []

    def initialize(self) -> Dict[str, bool]:
        """Connects to all configured and enabled MCP servers and discovers tools."""
        results: Dict[str, bool] = {}

        for s_cfg in self.config.servers:
            if not s_cfg.enabled:
                results[s_cfg.name] = False
                continue

            conn = MCPConnection(config=s_cfg, loop=self._loop)
            self._connections[s_cfg.name] = conn
            success = conn.connect_sync()
            results[s_cfg.name] = success

            if success:
                self._discover_tools_for_connection(conn)
            else:
                self.registry.unregister_server_tools(s_cfg.name)

        return results

    def _discover_tools_for_connection(self, conn: MCPConnection) -> None:
        """Discovers tools from a connected server and registers them with permissions."""
        async def _async_discover():
            return await conn.list_tools()

        try:
            future = asyncio.run_coroutine_threadsafe(_async_discover(), self._loop)
            raw_tools = future.result(timeout=conn.config.timeout_seconds)

            for t in raw_tools:
                is_action = (
                    conn.config.permissions == "action"
                    or t.name in DEFAULT_ACTION_TOOLS
                    or (hasattr(t, "annotations") and getattr(t.annotations, "destructiveHint", False))
                )
                perm = ToolPermission.ACTION if is_action else ToolPermission.READ

                input_schema = getattr(t, "input_schema", {}) or {}
                if hasattr(input_schema, "model_dump"):
                    input_schema = input_schema.model_dump()
                elif not isinstance(input_schema, dict):
                    input_schema = dict(input_schema)

                mcp_tool = MCPTool(
                    name=t.name,
                    description=getattr(t, "description", "") or "",
                    input_schema=input_schema,
                    server_source=conn.config.name,
                    permission=perm,
                    availability_status="available",
                )
                self.registry.register_tool(mcp_tool)

        except Exception as e:
            logger.error(f"Error discovering tools on '{conn.config.name}': {e}")
            self.registry.unregister_server_tools(conn.config.name)

    # Convenience pass-through methods to DynamicToolRegistry
    def list_all_tools(self) -> List[MCPTool]:
        return self.registry.list_all_tools()

    def list_available_tools(self) -> List[MCPTool]:
        return self.registry.list_available_tools()

    def get_tools_for_role(self, role: str) -> List[MCPTool]:
        return self.registry.get_tools_for_role(role)

    def select_tools_for_incident(self, incident_type: str, service: str = "") -> List[MCPTool]:
        return self.registry.select_tools_for_incident(incident_type, service)

    def get_server_status(self) -> Dict[str, Dict[str, Any]]:
        """Returns the connection status and error for all configured servers."""
        status = {}
        for name, conn in self._connections.items():
            status[name] = {
                "status": conn.state.value,
                "error": conn.error,
                "server_name": name,
            }
        return status

    # Backward compatibility property for discovered_tools dict
    @property
    def discovered_tools(self) -> Dict[str, MCPTool]:
        return {t.name: t for t in self.registry.list_all_tools()}

    def invoke_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        caller: str = "orchestrator",
        incident_state: Optional[Any] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Controlled tool-calling interface:
        1. Tool availability check.
        2. Input sanitization (payload size <=64KB, control characters stripped).
        3. Schema validation against JSON Schema.
        4. RBAC check (investigators blocked from ACTION tools).
        5. Human approval gating for ACTION tools.
        6. Server connection invocation with timeout.
        7. Untrusted result handling (no arbitrary shell execution).
        8. Sensitive credential redaction.
        9. Structured audit logging to JSONL.
        10. Execution history tracking.
        """
        start_time = time.perf_counter()
        now_iso = datetime.now(timezone.utc).isoformat()

        # 1. Tool Lookup
        tool = self.registry.get_tool(tool_name)
        if not tool or tool.availability_status != "available":
            err_msg = f"Tool '{tool_name}' not found or its MCP server is unavailable."
            self._log_and_record(
                now_iso, tool_name, "unknown", caller, "unknown", arguments, "failed", 0.0, err_msg
            )
            return {"success": False, "status": "failed", "error": err_msg}

        # 2. Input Sanitization
        try:
            sanitized_args = sanitize_input_arguments(arguments)
        except ValueError as ve:
            err_msg = f"Input validation error: {str(ve)}"
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, arguments, "failed", 0.0, err_msg
            )
            return {"success": False, "status": "failed", "error": err_msg}

        # 3. JSON Schema Validation
        valid_schema, schema_err = self.registry.validate_arguments(tool_name, sanitized_args)
        if not valid_schema:
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "failed", 0.0, schema_err
            )
            return {"success": False, "status": "failed", "error": schema_err}

        # 4. RBAC Check for Investigation Agents
        caller_lower = caller.lower()
        is_investigator = any(role in caller_lower for role in ["log_analyst", "metrics_analyst", "deploy_analyst", "analyst", "investigator"])
        if is_investigator and tool.permission == ToolPermission.ACTION:
            err_msg = f"SECURITY VIOLATION: Analyst role '{caller}' is forbidden from invoking action tool '{tool_name}'."
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "blocked", 0.0, err_msg
            )
            return {"success": False, "status": "blocked", "error": err_msg}

        # 5. Human Approval Gating for ACTION Tools
        if tool.permission == ToolPermission.ACTION:
            approval_decision = None
            if incident_state and hasattr(incident_state, "approval_status"):
                decision_obj = getattr(incident_state.approval_status, "decision", None)
                approval_decision = getattr(decision_obj, "value", decision_obj)

            if str(approval_decision).upper() != "APPROVED":
                err_msg = (
                    f"APPROVAL GATE BLOCKED: Action tool '{tool_name}' requires explicit human approval. "
                    f"Current approval status: '{approval_decision or 'NONE'}'."
                )
                self._log_and_record(
                    now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "blocked", 0.0, err_msg
                )
                return {"success": False, "status": "blocked", "error": err_msg}

        # 6. Execute on Connected MCP Session
        conn = self._connections.get(tool.server_source)
        if not conn or conn.state != ConnectionState.CONNECTED:
            err_msg = f"Connection for server '{tool.server_source}' is not active (state: {conn.state.value if conn else 'none'})."
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "failed", 0.0, err_msg
            )
            return {"success": False, "status": "failed", "error": err_msg}

        timeout_val = timeout or conn.config.timeout_seconds

        async def _async_call():
            return await conn.call_tool(tool_name, arguments=sanitized_args, timeout=timeout_val)

        try:
            future = asyncio.run_coroutine_threadsafe(_async_call(), self._loop)
            call_res = future.result(timeout=timeout_val)
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)

            # Extract content from MCP ToolResult
            content_text = ""
            if hasattr(call_res, "content") and call_res.content:
                for block in call_res.content:
                    if hasattr(block, "text"):
                        content_text += block.text

            # Parse structured JSON result
            parsed_data: Any = None
            if content_text:
                try:
                    parsed_data = json.loads(content_text)
                except json.JSONDecodeError:
                    parsed_data = {"raw_output": content_text}
            else:
                parsed_data = {"raw_output": str(call_res)}

            is_error = getattr(call_res, "is_error", False)
            status_val = "failed" if is_error else "success"

            self._log_and_record(
                now_iso,
                tool_name,
                tool.server_source,
                caller,
                tool.permission.value,
                sanitized_args,
                status_val,
                duration_ms,
                content_text if is_error else None,
                result=parsed_data,
            )

            if isinstance(parsed_data, dict):
                return parsed_data
            return {"success": not is_error, "data": parsed_data}

        except (asyncio.TimeoutError, concurrent_TimeoutError):
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            timeout_used = timeout or conn.config.timeout_seconds
            err_msg = f"TIMEOUT: Tool '{tool_name}' timed out after {timeout_used}s."
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "timeout", duration_ms, err_msg
            )
            return {"success": False, "status": "timeout", "error": err_msg}

        except Exception as e:
            duration_ms = round((time.perf_counter() - start_time) * 1000.0, 2)
            err_msg = f"Tool '{tool_name}' execution failed: {str(e)}"
            self._log_and_record(
                now_iso, tool_name, tool.server_source, caller, tool.permission.value, sanitized_args, "failed", duration_ms, err_msg
            )
            return {"success": False, "status": "failed", "error": err_msg}

    def _log_and_record(
        self,
        timestamp: str,
        tool_name: str,
        server_name: str,
        caller: str,
        permission: str,
        arguments: Dict[str, Any],
        status: str,
        duration_ms: float,
        error: Optional[str] = None,
        result: Optional[Any] = None,
    ) -> None:
        """Appends to audit log and internal execution history with redacted secrets."""
        redacted_args = redact_sensitive_data(arguments, self.config.redact_keys)
        redacted_result = redact_sensitive_data(result, self.config.redact_keys) if result is not None else None

        record = {
            "timestamp": timestamp,
            "tool_name": tool_name,
            "server_name": server_name,
            "caller": caller,
            "permission": permission,
            "arguments": redacted_args,
            "status": status,
            "duration_ms": duration_ms,
            "error": error,
        }

        self.execution_history.append({**record, "result": redacted_result})

        with self._audit_lock:
            try:
                self.audit_log_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self.audit_log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record) + "\n")
            except Exception as e:
                logger.error(f"Failed to write to audit log {self.audit_log_file}: {e}")

    def get_audit_records(self) -> List[Dict[str, Any]]:
        """Returns all records from the audit log."""
        if not self.audit_log_file.exists():
            return []
        records = []
        with self._audit_lock:
            with open(self.audit_log_file, "r", encoding="utf-8") as f:
                for line in f:
                    line_str = line.strip()
                    if line_str:
                        try:
                            records.append(json.loads(line_str))
                        except Exception:
                            continue
        return records

    def close(self) -> None:
        """Closes all active sessions and shuts down the background loop."""
        for conn in list(self._connections.values()):
            conn.close_sync()
        self._connections.clear()

        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=2.0)
            if not self._loop.is_closed():
                self._loop.close()
        except Exception:
            pass


from concurrent.futures import TimeoutError as concurrent_TimeoutError
