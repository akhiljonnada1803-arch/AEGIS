"""Protocol interfaces for AEGIS v2 Dependency Inversion and Interface Segregation."""

from core.interfaces.protocols import (
    CostRecorderProtocol,
    MCPClientProtocol,
    MemoryRepositoryProtocol,
    PrivacyGatewayProtocol,
)

__all__ = [
    "CostRecorderProtocol",
    "MCPClientProtocol",
    "MemoryRepositoryProtocol",
    "PrivacyGatewayProtocol",
]

