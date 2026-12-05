# PostgreSQL Storage Parity Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. Call-Site Closure Verification
Verified via `grep -rn -E "(sqlite3|get_connection\()" backend/`:
- **0 direct SQLite call sites** remain in `main.py`, `guard.py`, `auth.py`, `cmms/outbox.py`, `cmms/sandbox.py`, `tools/*.py`, or `store/seed.py`.
- All persistence routes through `StorageBackend` in `shiftvoice/backend/app/store/storage.py` (`SQLiteStorageBackend` and `PostgresStorageBackend`), with `db.py` delegating `equipment_exists` and `log_audit` when `STORAGE_BACKEND=postgres`.

## 2. Repository Parity Matrix
Both `SQLiteStorageBackend` and `PostgresStorageBackend` implement identical typed contracts for:
- `init_schema()`, `ping()`, `check_readiness()`, `seed_reference_data()`
- `equipment_exists()`, `get_spare_stock()`, `get_briefing_items()`, `get_floor_state()`
- `insert_work_order()`, `insert_handover()`, `insert_safety_notice()`, `insert_knowledge_entry()`, `log_audit()`
- `upsert_session()`, `get_session()`, `expire_stale_sessions()`, `consume_ws_nonce()`
- `ActionGuard` pending-action lifecycle (`propose_pending_action`, `claim_pending_action_for_confirm`, `complete_pending_action`, `fail_pending_action`, `reconcile_stale_pending_actions`, `claim_failed_action_for_recovery`)
- `cmms_outbox` (`enqueue_outbox_item`, `claim_single_outbox_item`, `claim_due_outbox_items`, `finalize_outbox_item`, `reconcile_stale_outbox_items`, `list_outbox_items`) and `sandbox_mirror_upsert()` / `list_sandbox_mirror()`

## 3. Execution Status
- **SQLite Parity Suite:** **135 passed** (`tests/` offline suite).
- **Live PostgreSQL Integration (`test_postgres_storage_backend_live_integration`):** **SKIPPED locally** (`POSTGRES_TEST_URL` / `psycopg` unavailable locally); configured to run in GitHub Actions `postgres-ci` (`pgvector/pgvector:pg16`).
