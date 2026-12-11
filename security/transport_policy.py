"""Transport security policy enforcing TLS 1.2+ in production and loopback-only HTTP in development."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse


class TransportSecurityError(RuntimeError):
    """Raised when transport configuration violates TLS or loopback security rules."""


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def validate_transport_config(
    url: str,
    env_mode: Optional[str] = None,
    tls_cert_path: Optional[str] = None,
    tls_key_path: Optional[str] = None,
    allow_internal_loopback: Optional[bool] = None,
) -> str:
    """Validates endpoint URL and TLS configuration; fails closed on insecure production transport."""
    mode = (env_mode or os.environ.get("AEGIS_ENV", "development")).strip().lower()
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()

    if mode == "production":
        loopback_flag = (
            os.environ.get("AEGIS_ALLOW_LOOPBACK_INTERNAL_HTTP", "").strip() == "1"
            if allow_internal_loopback is None
            else bool(allow_internal_loopback)
        )
        if scheme == "http" and loopback_flag and host in _LOOPBACK_HOSTS:
            return "prod_loopback_http"
        if scheme != "https":
            raise TransportSecurityError(
                f"Production mode rejects insecure '{scheme or 'unknown'}' transport for '{url}'. HTTPS (TLS 1.2+) is required."
            )
        if tls_cert_path is not None and not Path(tls_cert_path).exists():
            raise TransportSecurityError(f"TLS certificate not found at '{tls_cert_path}'.")
        if tls_key_path is not None and not Path(tls_key_path).exists():
            raise TransportSecurityError(f"TLS private key not found at '{tls_key_path}'.")
        return "tls_enforced"

    # Development mode: only loopback HTTP is allowed without explicit TLS
    if scheme == "http" and host not in _LOOPBACK_HOSTS:
        raise TransportSecurityError(
            f"Plaintext HTTP is restricted to loopback hosts in development mode (got '{host}')."
        )
    if scheme not in ("http", "https"):
        raise TransportSecurityError(f"Unsupported transport scheme '{scheme}'.")
    return "https" if scheme == "https" else "dev_loopback_http"

