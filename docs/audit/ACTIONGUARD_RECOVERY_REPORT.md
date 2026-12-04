# ActionGuard Recovery Report

**Branch:** `fix/ci-and-transactional-guard`  
**Files Reviewed:** `shiftvoice/backend/app/guard.py`, `shiftvoice/backend/app/store/schema.sql`, `shiftvoice/backend/app/config.py`, `shiftvoice/backend/app/tools/{log_handover,create_work_order,flag_safety_issue,save_knowledge_entry,registry}.py`

---

## 1. Durable Action Lifecycle
`ActionGuard` persists every proposed write in SQLite (`pending_actions` + `session_action_counts`) with the following states:
- `PENDING` — Created by `propose_action()` with `idempotency_key = f"idem-{pending_id}"`, `args_hash` (SHA-256), `expires_at` (`120s` default TTL), and `attempt_count = 0`.
- `PROCESSING` — Atomically claimed inside `BEGIN IMMEDIATE` (`WHERE pending_id = ? AND session_id = ? AND status = 'PENDING'`) with `processing_started_at`, `lease_expires_at` (`30s` default via `ACTION_LEASE_SECONDS`), and `attempt_count += 1`.
- `COMPLETED` — Recorded after `executor` returns, storing `completed_at` and `result_json`. Replay attempts receive `already_completed: True` and do not re-execute.
- `FAILED` — Recorded if `executor` raises or if `reconcile_stale_actions()` expires a stale `PROCESSING` lease (`lease_expires_at < now`).
- `CANCELLED` / `EXPIRED` — Terminal states on explicit user rejection or TTL timeout.

## 2. Schema Migration Compatibility
`ActionGuard._ensure_pending_table()` inspects `PRAGMA table_info(pending_actions)` and runs `ALTER TABLE pending_actions ADD COLUMN ...` for any missing lifecycle columns (`status`, `processing_started_at`, `lease_expires_at`, `completed_at`, `attempt_count`, `idempotency_key`, `result_json`, `error_text`), ensuring existing SQLite databases upgrade cleanly without data loss.

## 3. Idempotent Business Writes & Reconciliation Semantics
- All 4 write tools (`log_handover`, `create_work_order`, `flag_safety_issue`, `save_knowledge_entry`) accept an optional `idempotency_key` forwarded by `execute_write_tool()`.
- When `idempotency_key` is supplied, deterministic IDs (`HND-<sha256[:8]>`, `WO-<sha256[:8]>`, `SAF-<sha256[:8]>`, `KB-<sha256[:8]>`) and `INSERT OR IGNORE` + existing-row lookup prevent duplicate business rows if a process crashes after committing the business write but before recording `COMPLETED`.
- `reconcile_stale_actions()` transitions expired `PROCESSING` leases to `FAILED` and decrements `session_action_counts`; `recover_failed_action()` atomically transitions `FAILED -> PROCESSING` and re-runs `executor` with the same `idempotency_key`.

## 4. Guarantees & Known Limitations
- **Guarantee:** Atomic single-winner lease claim per `PENDING` action across threads/processes sharing SQLite, plus idempotent SQLite business writes on reconciliation.
- **Limitation:** Because business writes and the `pending_actions` state update use separate SQLite connections (no cross-DB 2PC), a crash between business write commit and `COMPLETED` recording leaves the action in `PROCESSING` until `reconcile_stale_actions()` + `recover_failed_action()` run. Therefore, ShiftVoice does **not** claim distributed exactly-once execution without reconciliation.
