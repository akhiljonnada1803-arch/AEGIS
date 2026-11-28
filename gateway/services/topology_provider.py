"""Infrastructure topology provider for the AEGIS FastAPI gateway."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List

from state import IncidentState, IncidentStatus


class TopologyProvider:
    """Computes live service topology and incident stage overlays."""

    def __init__(
        self,
        nodes: List[Dict[str, Any]],
        edges: List[Dict[str, str]],
        tcp_checker: Callable[[int], bool],
        status_mapper: Callable[[IncidentStatus], tuple[str, str]],
    ) -> None:
        seen_ids: set[str] = set()
        deduped_nodes: List[Dict[str, Any]] = []
        for n in nodes:
            nid = str(n.get("id", "")).strip()
            if nid and nid not in seen_ids:
                seen_ids.add(nid)
                deduped_nodes.append(n)
        self.nodes = deduped_nodes
        self.edges = [
            e for e in edges
            if e.get("source") in seen_ids and e.get("target") in seen_ids
        ]
        self.tcp_checker = tcp_checker
        self.status_mapper = status_mapper

    def get_node(self, node_id: str) -> Dict[str, Any] | None:
        for n in self.nodes:
            if n.get("id") == node_id:
                return n
        return None

    def build_topology(self, sessions: Dict[str, IncidentState]) -> Dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        ev_live = self.tcp_checker(8791)
        affected_map: Dict[str, Dict[str, str]] = {}

        for st in sessions.values():
            svc = st.alert.service
            status_str, phase_str = self.status_mapper(st.status)
            if st.status in (IncidentStatus.CLOSED, IncidentStatus.RECOVERED):
                node_status = "healthy"
            elif st.status == IncidentStatus.ESCALATED:
                node_status = "critical"
            elif st.status in (
                IncidentStatus.SIMULATED_EXECUTION,
                IncidentStatus.VERIFICATION,
                IncidentStatus.APPROVED,
            ):
                node_status = "degraded"
            elif st.severity.upper() in ("P1", "SEV-1"):
                node_status = "critical"
            else:
                node_status = "degraded"

            affected_map[svc] = {
                "status": node_status,
                "phase": phase_str,
                "incident_status": status_str,
                "incident_id": st.incident_id,
            }

        result_nodes = []
        for n in self.nodes:
            nid = n["id"]
            if nid in affected_map:
                info = affected_map[nid]
                status = info["status"]
                src = "scenario"
                meta = {
                    "layer": n["layer"],
                    "phase": info["phase"],
                    "incident_status": info["incident_status"],
                    "incident_id": info["incident_id"],
                }
            else:
                status = "unknown"
                src = "live" if ev_live else "unavailable"
                meta = {"layer": n["layer"]}

            result_nodes.append({
                "id": nid,
                "name": n["name"],
                "type": n["type"],
                "layer": n["layer"],
                "status": status,
                "source": src,
                "updated_at": now,
                "metadata": meta,
            })

        return {"nodes": result_nodes, "edges": self.edges, "updated_at": now}

