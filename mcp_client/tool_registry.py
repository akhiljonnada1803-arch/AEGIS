"""
tool_registry.py — Dynamic Tool Registry for Discovered Model Context Protocol (MCP) Tools.

Maintains:
- Tool metadata, descriptions, JSON schemas, source server, and availability status.
- Role-Based Access Control (RBAC): investigation vs action permissions.
- Incident-aware tool relevance selection.
- Argument schema validation using JSON Schema.
"""

from __future__ import annotations

import enum
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

import jsonschema

logger = logging.getLogger("DynamicToolRegistry")


class ToolPermission(str, enum.Enum):
    READ = "read"
    ACTION = "action"


@dataclass
class MCPTool:
    name: str
    description: str
    input_schema: Dict[str, Any]
    server_source: str
    permission: ToolPermission = ToolPermission.READ
    availability_status: str = "available"  # "available" or "unavailable"


class DynamicToolRegistry:
    """Central in-memory registry of tools discovered from connected MCP servers."""

    def __init__(self) -> None:
        self._tools: Dict[str, MCPTool] = {}

    def register_tool(self, tool: MCPTool) -> None:
        """Registers or updates a discovered tool."""
        self._tools[tool.name] = tool
        logger.debug(
            f"Registered MCP tool: '{tool.name}' from server '{tool.server_source}' "
            f"(permission: {tool.permission.value}, status: {tool.availability_status})"
        )

    def unregister_server_tools(self, server_source: str) -> None:
        """Removes or marks unavailable all tools provided by a given server."""
        for name, tool in list(self._tools.items()):
            if tool.server_source == server_source:
                tool.availability_status = "unavailable"

    def get_tool(self, name: str) -> Optional[MCPTool]:
        """Retrieves tool metadata by name."""
        return self._tools.get(name)

    def list_all_tools(self) -> List[MCPTool]:
        """Returns all registered tools regardless of status."""
        return list(self._tools.values())

    def list_available_tools(self) -> List[MCPTool]:
        """Returns only currently available tools."""
        return [t for t in self._tools.values() if t.availability_status == "available"]

    def get_tools_for_role(self, role: str) -> List[MCPTool]:
        """
        Role-Based Access Control (RBAC):
        - Investigation agents ('log_analyst', 'metrics_analyst', 'deploy_analyst', etc.)
          can only access READ tools.
        - Orchestrator and Remediation agents can access both READ and ACTION tools.
        """
        role_lower = role.lower()
        investigation_roles = {
            "log_analyst",
            "metrics_analyst",
            "deploy_analyst",
            "analyst",
            "investigator",
        }

        available = self.list_available_tools()
        if any(inv in role_lower for inv in investigation_roles):
            return [t for t in available if t.permission == ToolPermission.READ]

        return available

    def select_tools_for_incident(
        self,
        incident_type: str,
        service: str = "",
        available_only: bool = True
    ) -> List[MCPTool]:
        """
        Intelligently selects the subset of available tools relevant to an incident.
        Investigative tools are selected for evidence collection, and remediation
        tools are selected for recovery planning.
        """
        candidates = self.list_available_tools() if available_only else self.list_all_tools()
        selected: List[MCPTool] = []

        # Keywords associated with incident capabilities
        investigation_keywords = {"search", "log", "metric", "query", "deploy", "history", "status", "health"}
        remediation_keywords = {"apply", "fix", "remediation", "action", "restart", "rollback", "revert", "scale"}

        for t in candidates:
            t_name_lower = t.name.lower()
            t_desc_lower = t.description.lower()

            is_investigation = any(k in t_name_lower or k in t_desc_lower for k in investigation_keywords)
            is_remediation = any(k in t_name_lower or k in t_desc_lower for k in remediation_keywords)

            if is_investigation or is_remediation:
                selected.append(t)

        return selected

    def validate_arguments(self, tool_name: str, arguments: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        """
        Validates arguments against the tool's JSON schema.
        Returns (True, None) if valid, or (False, error_reason) if invalid.
        """
        tool = self.get_tool(tool_name)
        if not tool:
            return False, f"Unknown tool: '{tool_name}'"

        schema = tool.input_schema
        if not schema or not isinstance(schema, dict) or schema.get("type") != "object":
            # If no detailed object schema is defined, argument dictionary is acceptable
            return True, None

        try:
            jsonschema.validate(instance=arguments, schema=schema)
            return True, None
        except jsonschema.ValidationError as ve:
            return False, f"Argument validation failed for tool '{tool_name}': {ve.message}"
        except Exception as e:
            return False, f"Schema validation error for tool '{tool_name}': {str(e)}"

