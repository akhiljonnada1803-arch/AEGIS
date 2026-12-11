# AEGIS — Security Architecture

## 1. Security Boundary Diagram

```mermaid
flowchart LR
  subgraph Untrusted["Untrusted / Browser Zone"]
    UI["React SPA\n(ApprovalQueue Modal = UX Safeguard Only)"]
    Logs["Incident Logs & Metrics\n(Untrusted Data)"]
  end

  subgraph Gateway["Gateway Boundary (gateway/app.py)"]
    CORS["CORSMiddleware\n(5173 / 8088)"]
    OpAuth["X-Operator-Id Check\n(401 if empty)"]
    GateCheck["GatewayController._lock\n(409 Conflict / Stale Proposal)"]
    Transport["TransportPolicy\n(HTTPS in prod, loopback in dev)"]
  end

  subgraph Privacy["Privacy & Sanitization (security/privacy_gateway.py)"]
    Sanitizer["EvidenceSanitizer\n(SecretDetector + PIIDetector + Prompt-Injection Neutralizer)"]
  end

  subgraph Authz["Cryptographic Authorization (state.py + apply_fix_server.py)"]
    HMAC["HMAC-SHA256 Token\n(issue_approval_token / verify_approval_token)"]
    Allow["ALLOWED_ACTIONS & ALLOWED_TARGETS\nAllowlists"]
    ValCheck["ENFORCE_VALIDATION=1\nSHA-256 Binding + 600s TTL"]
    ReplayDB[("SQLiteApprovalStore\nAtomic Single-Use")]
  end

  subgraph AtRest["Data at Rest (security/ + storage/)"]
    KMS["KeyManager\n(KEK/DEK, Key Separation)"]
    AES["EncryptionManager\n(AES-256-GCM)"]
    Ledger[("applied_fixes.jsonl\nmode: SIMULATION")]
  end

  UI -->|"POST /api/approvals/{id}/decision"| CORS --> OpAuth --> GateCheck
  Logs --> Sanitizer
  GateCheck -->|"threading.Event"| HMAC --> Allow --> ValCheck --> ReplayDB --> AES --> Ledger
  KMS --> AES
```

> **Critical Boundary Note:** The React `ApprovalQueue` confirmation modal (`role="dialog"`) is strictly a **UX safeguard** against operator mis-clicks. It is **not** a security boundary. All authorization, target/action allowlisting, validation binding, and replay protection are enforced server-side. Moreover, `apply_fix_server.py` performs **simulated execution only** (`"mode": "SIMULATION"`).

---

## 2. Security Controls Inventory & Classification

| Control | Implementation & Location | Classification |
| --- | --- | --- |
| **HMAC-SHA256 Approval Tokens** | `state.py` (`issue_approval_token`, `verify_approval_token`): binds `approval_id`, `incident_id`, `proposal_id`, `action`, `target_service`, `change_id`, `decision="APPROVED"`, `expires_at` (`ttl=300s`); verified with `hmac.compare_digest`. Production mode (`PRODUCTION_MODE=1` or `AEGIS_ENV=production`) fails closed if `APPROVAL_SIGNING_SECRET` is unset. | **Implemented and tested** (`tests/test_adversarial_security.py`, `tests/test_approval_bridge.py`) |
| **Approval Replay Protection** | `storage/approval_store.py` (`SQLiteApprovalStore.consume_approval`) uses `BEGIN IMMEDIATE` + `PRIMARY KEY (approval_id)` + `UNIQUE (proposal_id)`, plus ledger scan in `apply_fix_server.py`. | **Implemented and tested** (`tests/security_tests/test_approval_replay.py`) |
| **Validation Binding (`ENFORCE_VALIDATION=1`)** | `apply_fix_server.py`: verifies `validations.jsonl` SHA-256 over `incident_id|proposal_id|action|target|change_id`, status in `("passed", "warning")`, age `<= 600s`. | **Implemented and tested** (`tests/test_validation_enforcement.py`) |
| **Action & Target Allowlists** | `apply_fix_server.py`: `ALLOWED_ACTIONS = {"revert_config", "rollback_deploy", "restart_service", "scale_down"}` and `ALLOWED_TARGETS = {"checkout-api", "registration-api", "notification-service", "apache-service", "ssh-service"}`. | **Implemented and tested** |
| **Encryption at Rest & Key Separation** | `security/encryption_manager.py`, `security/key_manager.py`, `storage/encrypted_records.py`: AES-256-GCM envelope encryption (KEK/DEK) when `AEGIS_ENCRYPT_AT_REST=1`; refuses plaintext fallback without key (fail-closed) and rejects `AEGIS_DATA_ENCRYPTION_KEY == APPROVAL_SIGNING_SECRET`. | **Implemented and tested** (`tests/security_tests/test_encrypted_storage.py`, `test_key_management.py`) |
| **Privacy Gateway & Injection Defense** | `security/privacy_gateway.py`: `NFKC` normalization, secret/PII redaction, regex neutralization of prompt-injection markers, field allowlists, fail-closed on sanitizer error. | **Implemented and tested** (`tests/security_tests/test_privacy_gateway.py`) |
| **Transport Security Policy** | `security/transport_policy.py`: `validate_transport_config()` requires `https` + existing TLS cert/key in `AEGIS_ENV=production`; restricts HTTP to loopback in `development`. | **Implemented and tested** (`tests/security_tests/test_transport_security.py`) |
| **MCP SSE Bearer Auth** | `apply_fix_server.py` (`BearerAuthMiddleware`): enforces `Authorization: Bearer <ACTIONS_MCP_TOKEN>` via `hmac.compare_digest` when token is set. | **Implemented and tested** |
| **Gateway Operator Identity (`X-Operator-Id`)** | `gateway/app.py`: checks non-empty `X-Operator-Id` header or `req.approver` (`401` if empty), **without cryptographic authentication/session verification** (trusts caller-supplied header/body). | **Partially implemented** (identity presence checked, not authenticated) |
| **Gateway Read/Trigger Endpoints Auth** | `/api/health`, `/api/incidents`, `/api/incidents/trigger`, `/api/topology`, `/api/events`, `/api/ledger`, `/api/memory`, `/api/security/status` have **no authentication** on the FastAPI app itself. | **Not implemented** (relies on loopback binding + CORS) |
| **Input Validation** | Pydantic models (`TriggerRequest`, `ApprovalDecisionRequest`) + `alert.json` path existence check + `reason[:256]` truncation. | **Implemented and tested** |
| **Tamper-Evident Audit Chain** | `security/audit_integrity.py` (`AuditChain`): SHA-256 hash-chained records with optional AES-256-GCM body. | **Implemented and tested** (`test_v2_architecture.py`), **not wired into `gateway/app.py` runtime** |

---

## 3. Evidence and Confidence

- **Directly verified from source code:** All cryptographic primitives, allowlists, fail-closed checks, and unauthenticated gateway routes inspected in `state.py`, `apply_fix_server.py`, `gateway/app.py`, `security/*.py`, and `storage/*.py`.
- **Verified through tests:** `tests/security_tests/*`, `tests/test_adversarial_security.py`, `tests/test_validation_enforcement.py`, `tests/test_slice4_adversarial.py`.


## Operator Authentication Update (November 2026)

The earlier `X-Operator-Id` presence check described above is superseded by the operator-session implementation on `feat/operator-authentication`. The canonical FastAPI gateway now verifies an environment-provisioned operator credential, issues opaque SQLite-backed sessions in HttpOnly cookies, validates CSRF tokens and allowed origins on state-changing requests, and derives approval identity from the authenticated session. Operational REST routes and SSE require a session; only the minimal `GET /api/health/live` probe is public. The React command center now has a login/logout flow and no longer treats an editable operator label as identity proof.

See `docs/OPERATOR_AUTHENTICATION.md` for provisioning and deployment requirements. Runtime test verification remains pending.
