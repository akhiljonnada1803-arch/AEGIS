"""Cookie-based operator authentication for the AEGIS command center.

Credentials are bootstrapped from environment variables. Session identifiers are
opaque, random, stored only as SHA-256 hashes in SQLite, and never exposed to JS.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
from contextlib import contextmanager
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response

from state import resolve_production_mode

SESSION_COOKIE = "aegis_session"
CSRF_COOKIE = "aegis_csrf"
SESSION_TTL_SECONDS = 8 * 60 * 60
PASSWORD_ITERATIONS = 600_000
MAX_LOGIN_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60


@dataclass(frozen=True)
class Operator:
    username: str
    role: str = "admin"


def normalize_origin(url: str) -> str:
    """Normalize a URL or origin string to canonical 'scheme://netloc' (or '' if invalid)."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return ""
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    return f"{scheme}://{netloc}"


class OperatorAuth:
    """SQLite-backed sessions and bootstrap operator credentials."""

    def __init__(
        self,
        db_path: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        secure_cookie: Optional[bool] = None,
    ) -> None:
        password_from_environment = password is None
        self.username = (username if username is not None else os.getenv("AEGIS_OPERATOR_USERNAME", "")).strip()
        self.password = password if password is not None else os.getenv("AEGIS_OPERATOR_PASSWORD", "")
        self.db_path = Path(db_path or os.getenv("AEGIS_AUTH_DB_PATH", "data/auth/operator_auth.sqlite3"))
        is_prod, prod_err = resolve_production_mode()
        if prod_err:
            raise RuntimeError(prod_err)
        self.secure_cookie = secure_cookie if secure_cookie is not None else is_prod
        self.configured = bool(self.username and self.password)
        if self.configured:
            if self.password == "replace_with_a_unique_14_plus_character_password":
                raise RuntimeError("Replace the example AEGIS_OPERATOR_PASSWORD before starting the gateway.")
            if len(self.password) < 14:
                raise RuntimeError("AEGIS_OPERATOR_PASSWORD must contain at least 14 characters.")
            if len(self.username) > 80 or len(self.password) > 256:
                raise RuntimeError("AEGIS operator credentials exceed supported length limits.")
            parent_preexisted = self.db_path.parent.exists()
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name == "posix" and not parent_preexisted:
                os.chmod(self.db_path.parent, 0o700)
            self._initialize()
            if os.name == "posix" and self.db_path.exists():
                os.chmod(self.db_path, 0o600)
        # Do not retain the bootstrap password or pass it to child MCP processes.
        self.password = ""
        if password_from_environment:
            os.environ.pop("AEGIS_OPERATOR_PASSWORD", None)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 10000")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _password_hash(password: str, salt: bytes) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS operator_credentials (
                    username TEXT PRIMARY KEY,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    created_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS operator_sessions (
                    token_hash TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    csrf_hash TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS login_attempts (
                    key TEXT PRIMARY KEY,
                    failures INTEGER NOT NULL,
                    window_started REAL NOT NULL,
                    blocked_until REAL NOT NULL DEFAULT 0
                )
            """)
            row = conn.execute(
                "SELECT username FROM operator_credentials LIMIT 1"
            ).fetchone()
            if row is None:
                salt = secrets.token_bytes(16)
                digest = self._password_hash(self.password, salt)
                conn.execute(
                    "INSERT INTO operator_credentials(username,salt,password_hash,created_at) VALUES(?,?,?,?)",
                    (self.username, salt, digest, time.time()),
                )
            elif row["username"] != self.username:
                raise RuntimeError(
                    "AEGIS operator username differs from the provisioned account. "
                    "Use the existing username or rotate credentials through the documented reset procedure."
                )

    def _attempt_key(self, username: str, client_ip: str) -> str:
        return self._digest(f"{username.lower()}|{client_ip}")

    def _check_login_limit(self, key: str) -> None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM login_attempts WHERE key=?", (key,)).fetchone()
            if row and row["blocked_until"] > now:
                raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")
            if row and now - row["window_started"] > LOGIN_WINDOW_SECONDS:
                conn.execute("DELETE FROM login_attempts WHERE key=?", (key,))

    def _record_failure(self, key: str) -> None:
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM login_attempts WHERE key=?", (key,)).fetchone()
            if not row or now - row["window_started"] > LOGIN_WINDOW_SECONDS:
                failures, started = 1, now
            else:
                failures, started = row["failures"] + 1, row["window_started"]
            blocked = now + LOGIN_WINDOW_SECONDS if failures >= MAX_LOGIN_FAILURES else 0
            conn.execute(
                "INSERT OR REPLACE INTO login_attempts(key,failures,window_started,blocked_until) VALUES(?,?,?,?)",
                (key, failures, started, blocked),
            )

    def login(self, username: str, password: str, client_ip: str) -> tuple[str, str, Operator]:
        if not self.configured:
            raise HTTPException(status_code=503, detail="Operator authentication is not configured.")
        normalized = (username or "").strip()
        key = self._attempt_key(normalized, client_ip or "unknown")
        self._check_login_limit(key)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM operator_credentials WHERE username=?", (self.username,)
            ).fetchone()
        salt = row["salt"] if row else b"\0" * 16
        expected = row["password_hash"] if row else b"\0" * 32
        candidate = self._password_hash(password or "", salt)
        valid = hmac.compare_digest(candidate, expected) and hmac.compare_digest(normalized.encode('utf-8'), self.username.encode('utf-8'))
        if not valid:
            self._record_failure(key)
            raise HTTPException(status_code=401, detail="Invalid username or password.")
        with self._connect() as conn:
            conn.execute("DELETE FROM login_attempts WHERE key=?", (key,))
        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = time.time()
        with self._connect() as conn:
            conn.execute("DELETE FROM operator_sessions WHERE expires_at <= ?", (now,))
            conn.execute(
                "INSERT INTO operator_sessions(token_hash,username,csrf_hash,created_at,expires_at) VALUES(?,?,?,?,?)",
                (self._digest(session_token), self.username, self._digest(csrf_token), now, now + SESSION_TTL_SECONDS),
            )
        return session_token, csrf_token, Operator(self.username)

    def authenticate(self, request: Request) -> Operator:
        if not self.configured:
            raise HTTPException(status_code=503, detail="Operator authentication is not configured.")
        token = request.cookies.get(SESSION_COOKIE, "")
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required.")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT username, csrf_hash, expires_at FROM operator_sessions WHERE token_hash=?",
                (self._digest(token),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=401, detail="Session is invalid or expired.")
            if row["expires_at"] <= time.time():
                conn.execute("DELETE FROM operator_sessions WHERE token_hash=?", (self._digest(token),))
                raise HTTPException(status_code=401, detail="Session is invalid or expired.")
        request.state.operator_csrf_hash = row["csrf_hash"]
        return Operator(row["username"])

    @staticmethod
    def validate_origin(request: Request) -> None:
        origin = request.headers.get("origin")
        if not origin:
            return
        normalized = normalize_origin(origin)
        if not normalized:
            raise HTTPException(status_code=403, detail="Cross-origin request rejected.")
        configured = {
            norm
            for value in os.getenv("AEGIS_CORS_ORIGINS", "").split(",")
            if (norm := normalize_origin(value))
        }
        if not configured and os.getenv("AEGIS_ENV", "development").lower() != "production":
            configured = {
                "http://127.0.0.1:5173",
                "http://localhost:5173",
                "http://127.0.0.1:8088",
                "http://localhost:8088",
            }
        canonical_public = normalize_origin(os.getenv("AEGIS_PUBLIC_URL", ""))
        if canonical_public:
            configured.add(canonical_public)

        # Resolve effective request origin without blindly trusting X-Forwarded-Host:
        # only honor X-Forwarded-Proto=https when the request Host/netloc matches the
        # canonical public host (or request.url.netloc directly), preventing host spoofing.
        req_scheme = request.url.scheme.lower()
        req_netloc = (request.url.netloc or "").lower()
        fwd_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
        if req_scheme == "http" and fwd_proto == "https" and req_netloc:
            req_scheme = "https"
        request_origin = normalize_origin(f"{req_scheme}://{req_netloc}")

        if normalized != request_origin and normalized not in configured:
            raise HTTPException(status_code=403, detail="Cross-origin request rejected.")

    def require_csrf(self, request: Request) -> None:
        self.validate_origin(request)
        cookie_token = request.cookies.get(CSRF_COOKIE, "")
        header_token = request.headers.get("x-csrf-token", "")
        expected_hash = getattr(request.state, "operator_csrf_hash", "")
        if (
            not cookie_token
            or not header_token
            or not hmac.compare_digest(cookie_token, header_token)
            or not hmac.compare_digest(self._digest(cookie_token), expected_hash)
        ):
            raise HTTPException(status_code=403, detail="CSRF validation failed.")

    def revoke(self, request: Request) -> None:
        token = request.cookies.get(SESSION_COOKIE, "")
        if token:
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM operator_sessions WHERE token_hash=?", (self._digest(token),)
                )

    def set_session_cookies(self, response: Response, session_token: str, csrf_token: str) -> None:
        response.set_cookie(
            SESSION_COOKIE, session_token, max_age=SESSION_TTL_SECONDS, httponly=True,
            secure=self.secure_cookie, samesite="strict", path="/",
        )
        response.set_cookie(
            CSRF_COOKIE, csrf_token, max_age=SESSION_TTL_SECONDS, httponly=False,
            secure=self.secure_cookie, samesite="strict", path="/",
        )

    def clear_session_cookies(self, response: Response) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/", secure=self.secure_cookie, httponly=True, samesite="strict")
        response.delete_cookie(CSRF_COOKIE, path="/", secure=self.secure_cookie, httponly=False, samesite="strict")


def require_operator(request: Request) -> Operator:
    auth: OperatorAuth = request.app.state.operator_auth
    operator = auth.authenticate(request)
    request.state.operator = operator
    return operator


def require_operator_csrf(request: Request) -> Operator:
    operator = require_operator(request)
    request.app.state.operator_auth.require_csrf(request)
    return operator
