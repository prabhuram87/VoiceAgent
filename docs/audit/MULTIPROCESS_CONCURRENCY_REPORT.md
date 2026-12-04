# Multiprocess Concurrency & Crash Recovery Report

**Test File:** `shiftvoice/tests/test_guard_multiprocess.py`  
**Execution Mode:** `multiprocessing.get_context("spawn")` against a single shared SQLite database (`tmp_path / "shared.db"` via `DB_PATH`)

---

## Scenarios Verified

| Test | Scenario | Expected Behavior | Observed Result |
| --- | --- | --- | --- |
| `test_multiprocess_concurrent_confirmations_execute_at_most_once` | 4 separate OS processes wait on `Barrier(4)` and call `confirm_action()` simultaneously | Only 1 process claims `PENDING -> PROCESSING` and executes `create_work_order`; 3 fail; 1 row in `work_orders`; final status `COMPLETED` | **PASSED** (`1` executed, `3` rejected, `1` DB row) |
| `test_multiprocess_crash_after_claim_before_execution_recovers` | Child claims `PENDING -> PROCESSING` and exits via `os._exit(1)` before business write | `safety_notices` has `0` rows; `reconcile_stale_actions()` marks `FAILED`; `recover_failed_action()` completes with `1` `safety_notices` row | **PASSED** (`0` -> `FAILED` -> `1` row `COMPLETED`) |
| `test_multiprocess_crash_after_execution_before_completion_is_idempotent` | Child executes `create_work_order` (commits 1 row) then exits via `os._exit(1)` before `COMPLETED` | `work_orders` has `1` row; `reconcile_stale_actions()` -> `FAILED`; `recover_failed_action()` with same `idempotency_key` completes without duplicating row | **PASSED** (`1` row before & after recovery, status `COMPLETED`) |
| `test_multiprocess_session_mismatch_expired_cancel_and_rate_limit` | Cross-process session mismatch, expired TTL, cancellation (`CANCELLED`), and `MAX_ACTIONS_PER_SESSION=2` | Mismatch rejected; expired -> `EXPIRED`; cancel -> `CANCELLED`; 3rd proposal across process blocked by rate limit | **PASSED** |

**Suite Result:** `4 passed in 5.85s` (also included in full `pytest` run).
