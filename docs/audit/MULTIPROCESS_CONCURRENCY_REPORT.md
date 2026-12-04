# Multiprocess Concurrency & Recovery Report

**Test Files:** `shiftvoice/tests/test_guard_multiprocess.py` (4 tests), `shiftvoice/tests/test_guard_recovery.py` (4 tests), `shiftvoice/tests/test_idempotent_writes.py` (3 tests), `shiftvoice/tests/test_knowledge_recovery.py` (3 tests)

---

## Multiprocess & Crash Scenarios Verified (`spawn` Processes + Shared SQLite DB)

| Test | Scenario | Observed Result |
| --- | --- | --- |
| `test_multiprocess_concurrent_confirmations_execute_at_most_once` | 4 OS processes wait on `Barrier(4)` and call `confirm_action()` concurrently | **PASSED** (`1` executed, `3` rejected, `1` `work_orders` row, `COMPLETED`) |
| `test_multiprocess_crash_after_claim_before_execution_recovers` | Child claims `PENDING -> PROCESSING` and exits via `os._exit(1)` before business write | **PASSED** (`0` rows -> `reconcile_stale_actions` -> `FAILED` -> `recover_failed_action` -> `1` row `COMPLETED`) |
| `test_multiprocess_crash_after_execution_before_completion_is_idempotent` | Child executes `create_work_order` then exits via `os._exit(1)` before `COMPLETED` | **PASSED** (`1` row -> `FAILED` -> `recover_failed_action` -> `COMPLETED`, still `1` row) |
| `test_multiprocess_session_mismatch_expired_cancel_and_rate_limit` | Cross-process mismatch, expired TTL, cancel (`CANCELLED`), `MAX_ACTIONS_PER_SESSION=2` | **PASSED** |
| `test_startup_lifespan_reconciles_stale_actions_and_new_guard_recovers` | Simulated app restart (`TestClient` lifespan) reconciles stale `PROCESSING` row | **PASSED** |
| `test_concurrent_recover_failed_action_runs_at_most_once` | 8 concurrent threads race `recover_failed_action` via separate `ActionGuard()` instances | **PASSED** (`1` executed, `7` rejected) |
