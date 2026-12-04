# Session & Worker Scalability Design

## 1. Persisted vs. Instance-Local State
- **Persisted Durably (`sessions`, `pending_actions`, `cmms_outbox`, `ws_used_nonces`, `audit_log`):**
  - Session ownership (`owner_principal`), active `phase`, `listener_lang`, and `expires_at` (`SESSION_TTL_SECONDS=3600`).
  - `ActionGuard` pending proposals and lifecycle state (`PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`, `CANCELLED`, `EXPIRED`).
  - `cmms_outbox` items with `worker_id`, `claimed_at`, `lease_expires_at`, and fencing checks.
  - Single-use WebSocket ticket nonces (`ws_used_nonces`).
- **Remains Instance-Local:**
  - Active WebSocket TCP connection (`WebSocket`), `LiveSessionManager` Gemini Live `AsyncSession`, and in-flight 16 kHz / 24 kHz PCM audio buffers.

## 2. Failure & Scaling Scenarios
- **Instance Restart / WebSocket Reconnect:** Client obtains a fresh single-use ticket from `POST /api/ws-ticket` and reconnects; `_assert_session_owner` enforces principal ownership from the durable `sessions` table, and `ActionGuard.get_active_pending()` recovers unconfirmed proposals.
- **Concurrent CMMS Workers:** Protected by atomic SQLite `BEGIN IMMEDIATE` (demo) or PostgreSQL `FOR UPDATE SKIP LOCKED` (`PostgresStorageBackend`) plus `worker_id` fencing in `_finalize_sync_attempt()`.
- **Redis Decision:** Redis is **not introduced**; PostgreSQL + short-lived HMAC WS tickets (`ws_used_nonces`) cover session ownership, nonces, and worker leases without extra infrastructure.
