# Session & WebSocket Reconnect Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. Reconnect & Ownership Design (`shiftvoice/backend/app/main.py`)
- `/ws/voice` accepts optional `session_id`.
- On reconnect, `main.py` loads the durable `sessions` row via `get_storage_backend().get_session(session_id)`:
  - Rejects cross-principal reconnects (`owner_principal != principal`) with WebSocket close code `1008` (`Forbidden`).
  - Restores `FlowStateMachine` `phase` and `listener_lang`, and queries `ActionGuard.get_active_pending(session_id)` to rehydrate pending confirmation context into the new `LiveSessionManager` system instruction without replaying unconfirmed writes.
- **Explicit Distinction:** Creating a new WebSocket creates a **new** Gemini Live `AsyncSession`; the original Live session, TCP socket, and PCM audio buffers remain instance-local and do not survive a process restart.

## 2. Tests Executed
- `test_durable_session_ownership_survives_in_memory_cache_clear`: **PASS**
- `test_pgvector_migration_sql_and_reconnect_cross_owner_rejected`: **PASS**
