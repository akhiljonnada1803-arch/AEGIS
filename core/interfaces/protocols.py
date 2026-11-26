"""Lightweight structural Protocol interfaces for AEGIS backend components."""

from __future__ import annotations

from typing import Any, Dict, Iterable, Optional, Protocol


class MCPClientProtocol(Protocol):
    def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        ...


class MemoryRepositoryProtocol(Protocol):
    def find_similar(self, query: str) -> Optional[Dict[str, Any]]:
        ...


class CostRecorderProtocol(Protocol):
    def record_usage(self, usage: Dict[str, Any]) -> Any:
        ...


class PrivacyGatewayProtocol(Protocol):
    def prepare_for_llm(
        self,
        payload: Any,
        allowlist: Optional[Iterable[str]] = None,
    ) -> Any:
        ...

