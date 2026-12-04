# CMMS / ERP Outbox Integration Report

## 1. Implementation Summary
- **Package:** `shiftvoice/backend/app/cmms/`
  - `base.py` — CMMS adapter interface & payload contracts
  - `sandbox.py` — Local deterministic sandbox CMMS adapter
  - `rest.py` — HTTP REST CMMS adapter with secret redaction and retry classification
  - `outbox.py` — Durable SQLite outbox worker with atomic row claiming and exponential retry/backoff
- **Schema & Wiring:**
  - `shiftvoice/backend/app/store/schema.sql`
  - `shiftvoice/backend/app/config.py`
  - `shiftvoice/backend/app/tools/registry.py`

## 2. Architectural Guarantees
- **Transactional Decoupling via Outbox:** Local `ActionGuard` + SQLite business write commits first; CMMS synchronization is enqueued into the SQLite outbox. External CMMS downtime, timeouts, or 5xx responses **never** fail or roll back the local work order.
- **Guard Integrity:** The CMMS outbox cannot bypass `ActionGuard` confirmation/session checks.
- **Idempotency & Concurrency:** Duplicate enqueue calls are idempotent; concurrent outbox workers claim rows atomically without double-dispatching.
- **Failure Handling:**
  - Retryable errors (timeouts, network errors, HTTP 503) schedule automatic retries.
  - Permanent errors (HTTP 400) mark the outbox item permanently failed and require manual retry.
  - Partial syncs (e.g., work order vs. spare part reservation) are tracked independently.
  - Sensitive headers/secrets are redacted from error logs.

## 3. Test Verification (`shiftvoice/tests/test_cmms_outbox.py`)
All 9 CMMS outbox tests passed in the latest offline pytest run (`116 passed, 7 deselected in 7.64s`):
- `test_sandbox_mode_sync_work_order_and_spare_part`
- `test_rest_mode_201_success_and_secret_redaction`
- `test_rest_mode_network_error_and_timeout_schedule_retry`
- `test_rest_mode_503_retries_then_succeeds`
- `test_rest_mode_400_permanent_failure_and_manual_retry`
- `test_duplicate_enqueue_idempotency`
- `test_partial_work_order_and_spare_reservation_sync`
- `test_concurrent_outbox_workers_claim_atomically`
- `test_external_cmms_failure_does_not_fail_local_work_order_and_guard_cannot_be_bypassed`
