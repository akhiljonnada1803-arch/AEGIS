"""Gateway service collaborators extracted from GatewayController (SRP & OCP)."""

from gateway.services.health_service import DependencyHealthService
from gateway.services.topology_provider import TopologyProvider

__all__ = ["DependencyHealthService", "TopologyProvider"]

