# CMMS Outbox Crash Recovery Report

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Root Cause
`shiftvoice/backend/app/cmms/outbox.py` previously claimed rows into `SYNCING` without `claimed_at`, `lease_expires_at`, or `worker_id`, and `process_outbox_once()` only queried `SYNC_PENDING` and `RETRY_PENDING`. A process crash after claiming a row left it stuck in `SYNCING` indefinitely, and a stalled worker waking up later had no fencing check in `_finalize_sync_attempt()`.

## 2. Fix Implemented
- **Files Changed:** `shiftvoice/backend/app/cmms/outbox.py`, `shiftvoice/backend/app/cmms/__init__.py`, `shiftvoice/backend/app/main.py`, `shiftvoice/backend/app/config.py`
- **Lease Schema & Migration:** Added `claimed_at REAL`, `lease_expires_at REAL`, `worker_id TEXT` to `cmms_outbox` with `ALTER TABLE` migrations in `ensure_outbox_table()`.
- **Atomic Lease Claiming & Recovery:**
  - `_claim_single_outbox_row()` and `process_outbox_once()` assign `worker_id` and `lease_expires_at = now + cmms_lease_seconds` atomically inside `BEGIN IMMEDIATE`.
  - Added `reconcile_stale_outbox()` (invoked on FastAPI startup in `main.py` and at the start of `process_outbox_once()`) to recover expired `SYNCING` rows to `RETRY_PENDING` or `FAILED_REQUIRES_REVIEW` (when `attempt_count >= max_retries`) and log `cmms_outbox_recovered` in `audit_log`.
- **Worker Fencing:** `_finalize_sync_attempt()` updates `WHERE outbox_id = ? AND status = 'SYNCING' AND worker_id = ?`, returning `fenced=True, finalized=False` if a stale worker attempts to overwrite a reassigned/recovered row.
- **External Side-Effect Guarantee:** Idempotency keys (`cmms-wo-<wo_id>`) are preserved across retries and passed to `RestCMMSProvider` (`Idempotency-Key` header). If an external CMMS does not honor `Idempotency-Key`, duplicate external creation after a post-HTTP crash remains possible and requires manual reconciliation (`FAILED_REQUIRES_REVIEW` after `max_retries`). Exactly-once external execution is NOT claimed without provider-side idempotency.

## 3. Tests & Verification
- **`shiftvoice/tests/test_cmms_outbox.py` + `shiftvoice/tests/test_cmms_recovery_and_deploy.py`:** `15/15` passed (`9 + 6`), covering crash after claim, crash after external success with preserved idempotency key, unexpired lease protection, stale-worker fencing, 2-worker recovery race, retry exhaustion, and legacy schema migration.
