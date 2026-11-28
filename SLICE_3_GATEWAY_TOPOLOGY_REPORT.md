# AEGIS – Slice 3: Gateway Infrastructure Topology Integration (`SLICE_3_GATEWAY_TOPOLOGY_REPORT.md`)

**Date:** 2026-11-27  
**Scope:** Integrate `apache-service` and `ssh-service` into `gateway/app.py` (`INFRASTRUCTURE_NODES` / `INFRASTRUCTURE_EDGES`) and strengthen duplicate/unknown-service handling in `gateway/services/topology_provider.py` (no frontend, remediation authorization, or Git branch/commit changes).

---

## 1. Root Cause

`INFRASTRUCTURE_NODES` in `gateway/app.py` originally defined 12 service nodes (`tls-ingress`, `api-gateway`, `auth-broker`, `registration-api`, `checkout-api`, `notification-service`, `inventory-service`, `payment-gateway-adapter`, `search-indexer`, `primary-postgres`, `redis-session-cache`, `kafka-event-bus`) and omitted `"apache-service"` (`IR-007`) and `"ssh-service"` (`IR-008`). As a result, `TopologyProvider.build_topology()` could not surface status or phase overlays for Apache or SSH incidents on `/api/topology`.

---

## 2. Existing Topology Architecture

- `gateway/app.py` defines static node/edge definitions (`INFRASTRUCTURE_NODES`, `INFRASTRUCTURE_EDGES`) across four layers (`edge`, `core`, `app`, `data`) and injects them into `TopologyProvider`.
- `TopologyProvider.build_topology(sessions)` maps active `IncidentState.alert.service` entries to node statuses (`healthy`, `degraded`, `critical`, `unknown`) and attaches `phase`, `incident_status`, and `incident_id` metadata.
- Unknown services in `sessions` are ignored rather than injected as unverified nodes.

---

## 3. New Nodes and Relationships

Added two nodes and two grounded relationships (14 nodes, 16 edges total):
- **Node:** `{"id": "ssh-service", "name": "SSH Bastion Service", "type": "service", "layer": "core"}`
  - **Edge:** `{"source": "ssh-service", "target": "auth-broker"}` (SSH authentication/rate-limit enforcement path)
- **Node:** `{"id": "apache-service", "name": "Apache HTTP Service", "type": "service", "layer": "app"}`
  - **Edge:** `{"source": "tls-ingress", "target": "apache-service"}` (HTTP ingress traffic routed to Apache web server)

All 12 existing nodes and 14 existing edges were preserved unchanged.

---

## 4. Files Modified

- `gateway/app.py` — Added `apache-service` and `ssh-service` nodes and edges to `INFRASTRUCTURE_NODES` / `INFRASTRUCTURE_EDGES`.
- `gateway/services/topology_provider.py` — Added duplicate-ID node deduplication, invalid-edge filtering in `TopologyProvider.__init__`, and `get_node(node_id)` helper.
- `tests/test_gateway_api.py` — Updated `test_health_and_topology_endpoints` expected node/edge counts (`14` nodes, `>= 16` edges).
- `tests/test_gateway_topology.py` — Added Slice 3 topology test suite (3 tests).
- `SLICE_3_GATEWAY_TOPOLOGY_REPORT.md` — This report.

---

## 5. Tests Added

Created `tests/test_gateway_topology.py`:
1. `test_apache_and_ssh_nodes_registered_without_duplicates`: verifies `apache-service` and `ssh-service` appear in `/api/topology`, zero duplicate IDs exist, and all edges reference valid node IDs.
2. `test_node_lookup_and_incident_to_infrastructure_mapping`: verifies `get_node()` for `apache-service`, `ssh-service`, and `nonexistent-service`; verifies `IR-007` and `IR-008` map to `apache-service` and `ssh-service` with accurate status/incident metadata while an unregistered service does not inject phantom nodes.
3. `test_duplicate_node_prevention_in_provider`: verifies `TopologyProvider` deduplicates duplicate node IDs and filters edges with unknown endpoints.

---

## 6. Test Execution Results

1. **Topology & Gateway API Tests:**
   ```powershell
   $env:ENFORCE_VALIDATION="1"; python -m unittest tests.test_gateway_topology tests.test_gateway_api -v
   ```
   **Result:** **8/8 passed** (`7.434s`, `OK`).

2. **Full Python Suite (`ENFORCE_VALIDATION=1`):**
   ```powershell
   $env:ENFORCE_VALIDATION="1"; python -m unittest discover -s tests -p "test_*.py"
   ```
   **Result:** **154/154 passed** (`42.128s`, `OK`) — up from `151/151`.

---

## 7. Regression Results

Zero regressions across all 151 prior tests (including `test_gateway_api.py`, `test_incident_agent.py`, `test_evidence_fusion_normalization.py`, `test_adversarial_security.py`, `test_approval_bridge.py`, and `test_v2_architecture.py`).

---

## 8. Security Verification

- Topology registration is strictly read-only visualization/metadata: it does **not** modify `apply_fix_server.py` (`ALLOWED_TARGETS`, `ALLOWED_ACTIONS`), `remediation_executor.py`, approval callbacks, or HMAC-SHA256 verification.
- Unknown services in incident payloads cannot inject arbitrary nodes into `/api/topology` or obtain remediation authorization.

---

## 9. Remaining Issues (Out of Scope for Slice 3)

1. Frontend/backend API alignment between Rohit's `web/` light-theme UI (`/api/action`, `/api/scenario`, `/api/status`) and `gateway/app.py` (`frontend/`).
