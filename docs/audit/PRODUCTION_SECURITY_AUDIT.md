# Production Security Audit — ShiftVoice

**Branch:** `feature/production-hardening`  
**Audit Scope:** `shiftvoice/backend/app/auth.py`, `config.py`, `main.py`, `guard.py`, `frontend/app.js`

---

## 1. Authentication Model (Fail-Closed)
- **Production Enforcement (`auth.py:validate_auth_config`):** When `ENVIRONMENT=production`, `lifespan` refuses to start if `DEMO_ACCESS_TOKEN` is empty or if `ALLOW_DEV_AUTH_BYPASS=true`. HTTP endpoints fail closed with `503` and WebSocket connections close with `1008` if auth configuration is invalid.
- **Development Mode:** `ALLOW_DEV_AUTH_BYPASS=true` is strictly restricted to `ENVIRONMENT != production`.
- **Principal Binding:** Bearer / `X-API-Key` tokens are validated via `hmac.compare_digest()` and mapped to a non-secret principal (`token:<sha256_prefix>`) without logging credentials.

## 2. WebSocket Security (`POST /api/ws-ticket` -> `/ws/voice`)
- Long-lived `DEMO_ACCESS_TOKEN` values are **rejected** in `/ws/voice` URL query parameters (`?token=...` returns `1008`).
- Clients authenticate via `POST /api/ws-ticket` (Bearer token) to obtain a short-lived (`30s` TTL), single-use, HMAC-SHA256 signed ticket bound to their `principal` and a `jti` nonce persisted in SQLite (`ws_ticket_nonces`).
- `/ws/voice` validates `ticket` (or `Authorization: Bearer`) **before** calling `websocket.accept()`, blocking replay, expiration, and tampering.

## 3. Session Ownership & Security Controls
- Session IDs use `secrets.token_urlsafe(12)` and are bound to `_session_owners[session_id] = principal`.
- `/api/phase`, `/api/confirm`, and `/api/metrics?session_id=...` enforce `_assert_session_owner()` (`403 Forbidden` on cross-principal access).
- Added `enforce_request_size_limit` (`413 Payload Too Large` > `65536` bytes), `SlidingWindowRateLimiter` (`429` API / `1008` WS), strict CORS (`CORS_ALLOWED_ORIGINS`, `allow_credentials=False`), and sanitized `500` error responses.

## 4. Verification
- `tests/test_auth_and_security.py`: **8 passed** (fail-closed startup/503, dev bypass rejection in prod, single-use WS ticket & replay/expiry, `?token=` rejection, cross-principal `403`, `413` payload limit, `429`/`1008` rate limits, CORS, frontend ticket flow).
- `tests/test_security_and_persistence.py`: **5 passed**.
