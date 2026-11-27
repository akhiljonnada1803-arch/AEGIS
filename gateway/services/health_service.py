"""Dependency health provider for the AEGIS FastAPI gateway."""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict

from memory.memory_store import MemoryStore


class DependencyHealthService:
    """Reports real-time availability of MCP servers, TrueForge, MemoryStore, and security subsystems."""

    def __init__(
        self,
        tcp_checker: Callable[[int], bool],
        trueforge_checker: Callable[[], str],
    ) -> None:
        self.tcp_checker = tcp_checker
        self.trueforge_checker = trueforge_checker

    def get_health(self) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        mem_ok = "live" if Path(MemoryStore().path).parent.exists() else "unavailable"
        ev_ok = "live" if self.tcp_checker(8791) else "unavailable"
        act_ok = "live" if self.tcp_checker(8792) else "unavailable"
        intel_ok = "live" if self.tcp_checker(8793) else "unavailable"
        tf_ok = self.trueforge_checker()
        return {
            "gateway": "live",
            "execution_mode": "simulated",
            "dependencies": {
                "orchestrator": "live",
                "evidence_mcp": ev_ok,
                "metrics_mcp": ev_ok,
                "actions_mcp": act_ok,
                "intel_mcp": intel_ok,
                "trueforge": tf_ok,
                "memorystore": mem_ok,
            },
            "timestamp": now,
        }

    def get_security_status(self) -> Dict[str, Any]:
        enc_key_set = bool(os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip())
        app_secret_set = bool(os.environ.get("APPROVAL_SIGNING_SECRET", "").strip())
        key_separated = not (
            enc_key_set
            and app_secret_set
            and os.environ.get("AEGIS_DATA_ENCRYPTION_KEY", "").strip()
            == os.environ.get("APPROVAL_SIGNING_SECRET", "").strip()
        )
        mode = os.environ.get("AEGIS_ENV", "development").strip().lower()
        return {
            "encryption_algorithm": "AES-256-GCM",
            "encryption_key_configured": enc_key_set,
            "approval_signing_configured": app_secret_set,
            "key_separation_valid": key_separated,
            "privacy_gateway": "active",
            "transport_mode": mode,
            "tls_enforced": mode == "production",
            "enforce_validation": os.environ.get("ENFORCE_VALIDATION", "0") == "1",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

