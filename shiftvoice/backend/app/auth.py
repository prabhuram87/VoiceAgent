"""Authentication, WebSocket ticket issuance/verification, and security controls."""

from __future__ import annotations

import base64
from collections import defaultdict, deque
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from typing import Optional

from fastapi import Header, HTTPException, Request

from backend.app.config import Settings, get_settings
from backend.app.store.db import get_connection

_EPHEMERAL_TICKET_KEY = secrets.token_bytes(32)
_NONCE_LOCK = threading.Lock()


class SlidingWindowRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        if limit <= 0:
            return False
        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            q = self._events[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._events.clear()


_api_rate_limiter = SlidingWindowRateLimiter()
_ws_rate_limiter = SlidingWindowRateLimiter()


def reset_rate_limiters() -> None:
    """Reset API and WebSocket rate limiters (primarily for tests)."""
    _api_rate_limiter.reset()
    _ws_rate_limiter.reset()


def get_client_ip(request_or_ws: object) -> str:
    """Extract client IP safely from Request or WebSocket."""
    client = getattr(request_or_ws, "client", None)
    host = getattr(client, "host", None)
    return str(host) if host else "unknown"


def check_ws_rate_limit(client_ip: str, settings: Optional[Settings] = None) -> bool:
    """Check whether a WebSocket connection attempt is within the configured rate limit."""
    s = settings or get_settings()
    return _ws_rate_limiter.allow(client_ip, limit=s.ws_rate_limit_per_min)


def validate_auth_config(settings: Optional[Settings] = None) -> None:
    """Fail closed if production auth configuration is missing or unsafe."""
    s = settings or get_settings()
    env = s.environment.strip().lower()
    if env == "production":
        if not s.demo_access_token.strip():
            raise RuntimeError(
                "Fail-closed: DEMO_ACCESS_TOKEN must be configured when ENVIRONMENT=production."
            )
        if s.allow_dev_auth_bypass:
            raise RuntimeError(
                "Fail-closed: ALLOW_DEV_AUTH_BYPASS is not permitted when ENVIRONMENT=production."
            )


def validate_cors_origins(origins: list[str], allow_credentials: bool = False) -> list[str]:
    """Validate CORS origins, rejecting wildcard '*' when credentials are enabled."""
    if allow_credentials and "*" in origins:
        raise RuntimeError("Wildcard '*' CORS origin cannot be combined with allow_credentials=True.")
    return origins


def derive_principal(token: str) -> str:
    """Derive a non-secret principal identifier from an access token."""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]
    return f"token:{digest}"


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    """Extract Bearer token from an Authorization header value."""
    if authorization and authorization.lower().startswith("bearer "):
        tok = authorization[7:].strip()
        return tok or None
    return None


def authenticate_token(candidate: Optional[str], settings: Optional[Settings] = None) -> Optional[str]:
    """Validate a candidate token and return the authenticated principal, or None."""
    s = settings or get_settings()
    validate_auth_config(s)
    expected = s.demo_access_token.strip()
    if not expected:
        return "dev-anonymous"
    if not candidate:
        return None
    cleaned = candidate.strip()
    if hmac.compare_digest(cleaned, expected):
        return derive_principal(cleaned)
    return None


async def require_api_auth(
    request: Request,
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
) -> str:
    """FastAPI dependency enforcing fail-closed auth and API rate limiting."""
    s = get_settings()
    try:
        validate_auth_config(s)
    except RuntimeError:
        raise HTTPException(
            status_code=503,
            detail="Service unavailable: authentication configuration is invalid.",
        )

    if not _api_rate_limiter.allow(get_client_ip(request), limit=s.api_rate_limit_per_min):
        raise HTTPException(status_code=429, detail="Too Many Requests")

    if not s.demo_access_token.strip():
        return "dev-anonymous"

    bearer = extract_bearer_token(authorization)
    principal = authenticate_token(bearer, s) or authenticate_token(x_api_key, s)
    if not principal:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized: valid Bearer token or X-API-Key required.",
        )
    return principal


def _get_ticket_signing_key(settings: Settings) -> bytes:
    secret = settings.ws_ticket_secret.strip()
    if secret:
        return secret.encode("utf-8")
    token = settings.demo_access_token.strip()
    if token:
        return hmac.new(
            b"shiftvoice-ws-ticket-v1",
            token.encode("utf-8"),
            hashlib.sha256,
        ).digest()
    return _EPHEMERAL_TICKET_KEY


def issue_ws_ticket(principal: str, settings: Optional[Settings] = None) -> tuple[str, int]:
    """Issue a short-lived, single-use, HMAC-SHA256 signed WebSocket ticket."""
    s = settings or get_settings()
    ttl = max(1, int(s.ws_ticket_ttl_seconds))
    exp = time.time() + ttl
    payload = {
        "sub": principal,
        "exp": exp,
        "jti": secrets.token_urlsafe(16),
    }
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(
        _get_ticket_signing_key(s),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig}", ttl


def _consume_ticket_jti(jti: str, expires_at: float) -> bool:
    """Atomically record a ticket jti in SQLite; return False if already used."""
    with _NONCE_LOCK:
        conn = get_connection()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ws_ticket_nonces (
                    jti TEXT PRIMARY KEY,
                    expires_at REAL NOT NULL
                )
                """
            )
            now = time.time()
            conn.execute("DELETE FROM ws_ticket_nonces WHERE expires_at < ?", (now,))
            try:
                conn.execute(
                    "INSERT INTO ws_ticket_nonces (jti, expires_at) VALUES (?, ?)",
                    (jti, expires_at),
                )
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
        finally:
            conn.close()


def verify_ws_ticket(ticket: str, settings: Optional[Settings] = None) -> Optional[str]:
    """Verify signature, expiration, and single-use jti; return principal or None."""
    if not ticket or "." not in ticket:
        return None
    parts = ticket.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig = parts
    if not payload_b64 or not sig:
        return None

    s = settings or get_settings()
    expected_sig = hmac.new(
        _get_ticket_signing_key(s),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return None

    try:
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
    except Exception:
        return None

    if not isinstance(payload, dict):
        return None
    sub = payload.get("sub")
    jti = payload.get("jti")
    exp = payload.get("exp")
    if not isinstance(sub, str) or not sub or not isinstance(jti, str) or not jti:
        return None
    if not isinstance(exp, (int, float)) or time.time() > float(exp):
        return None

    if not _consume_ticket_jti(jti, float(exp)):
        return None
    return sub
