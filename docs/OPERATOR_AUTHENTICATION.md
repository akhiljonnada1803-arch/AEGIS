# AEGIS Operator Authentication

The command-center API uses server-side operator sessions. The browser never receives the session signing material or the TrueForge/MCP approval token.

## Provision the first operator

1. Copy `.env.example` to `.env`.
2. Set:
   - `AEGIS_OPERATOR_USERNAME`: the initial operator username.
   - `AEGIS_OPERATOR_PASSWORD`: a unique password of at least 14 characters (use a password manager).
   - `AEGIS_AUTH_DB_PATH`: a persistent, writable path for the SQLite session database.
3. Keep `.env` out of version control and restrict filesystem access to the service account.
4. Restart the gateway. The first start provisions the operator credential using PBKDF2-HMAC-SHA256 with a random salt (600,000 iterations). Subsequent starts reuse the stored verifier; changing the environment password does not silently overwrite the provisioned credential.

The authentication database is operational state, not a disposable cache. Back it up securely and protect it with OS-level permissions. To rotate a forgotten initial credential, stop the gateway, make a protected backup of the database, remove only the `operator_credentials` row (or perform an approved credential-reset migration), set the new environment password, and restart. Existing sessions should be revoked during credential rotation.

## Session and request security

- Login returns an opaque 256-bit random session identifier in an `HttpOnly`, `SameSite=Strict` cookie. Only its SHA-256 digest is stored in SQLite.
- The separate CSRF cookie is paired with the `X-CSRF-Token` request header. State-changing routes require a valid authenticated session and CSRF token.
- Sessions expire after eight hours. Logout revokes the server-side session and clears both cookies.
- Login failures are rate-limited per username and client address (five failures per 15-minute window).
- Password verification uses constant-time digest comparison and a dummy hash path for unknown usernames.
- Production cookies set `Secure`. Production deployment must use HTTPS end-to-end (or a correctly configured trusted TLS-terminating proxy), set `AEGIS_ENV=production` and `AEGIS_PUBLIC_URL`, and explicitly configure `AEGIS_CORS_ORIGINS` if the UI is served from a separate trusted origin. Development permits only the documented localhost Vite/gateway origins by default.
- Do not expose the gateway directly to the public internet without a hardened reverse proxy, TLS, network controls, and operational monitoring.

## Protected routes

Only `GET /api/health/live` is intentionally public for minimal liveness checks. Detailed `GET /api/health` requires an authenticated operator. Authentication endpoints are `POST /api/auth/login`, `GET /api/auth/me`, and `POST /api/auth/logout`. All other `/api/*` operational routes, including legacy compatibility routes and SSE, require an authenticated operator session. Mutating routes additionally require CSRF validation.

Approval decisions derive the operator identity from the authenticated server-side session. Caller-supplied `X-Operator-ID` and `approver` fields are not accepted as identity proof. Approval IDs must be explicit; the legacy endpoint no longer selects an arbitrary latest pending approval.

## Current scope and follow-up

This initial implementation provisions one operator account from environment configuration. It deliberately does not provide public self-registration or password-reset endpoints. Multi-operator administration, roles beyond the initial admin role, MFA, credential rotation UX, idle-session refresh, and centralized identity-provider integration should be separate reviewed changes.
