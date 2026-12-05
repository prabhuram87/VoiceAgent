# PostgreSQL Transaction & Concurrency Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. PostgreSQL Locking & Transaction Semantics Implemented
- **ActionGuard Confirmation & Recovery (`claim_pending_action_for_confirm`, `claim_failed_action_for_recovery`):**
  - Uses `SELECT * FROM pending_actions WHERE pending_id = %s FOR UPDATE` and `SELECT action_count FROM session_action_counts WHERE session_id = %s FOR UPDATE` inside a single transaction.
- **CMMS Outbox Claiming & Recovery (`claim_due_outbox_items`, `reconcile_stale_outbox_items`):**
  - Uses `FOR UPDATE SKIP LOCKED` + `UPDATE ... RETURNING` so concurrent workers never double-claim rows, plus `WHERE outbox_id = %s AND status = 'SYNCING' AND worker_id = %s` fencing on finalization.
- **Single-Use WebSocket Nonce (`consume_ws_nonce`):**
  - Uses `INSERT INTO ws_used_nonces ... ON CONFLICT (nonce) DO NOTHING` and returns `cur.rowcount == 1`.
- **Idempotent Business Writes:**
  - Uses `ON CONFLICT (...) DO NOTHING` with payload-conflict verification (`ValueError` on mismatched reuse).

## 2. Test Status
- SQLite multiprocess & thread concurrency tests (`test_guard_multiprocess.py`, `test_cmms_recovery_and_deploy.py`): **PASS**.
- Live PostgreSQL concurrency test (`ThreadPoolExecutor` 2-thread confirmation race in `test_postgres_storage_backend_live_integration`): **SKIPPED locally** (no local PostgreSQL server); executes in GitHub Actions `postgres-ci`.
