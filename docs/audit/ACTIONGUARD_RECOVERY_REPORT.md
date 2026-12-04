# ActionGuard Recovery Report

**Branch:** `fix/ci-and-transactional-guard`  
**Files Reviewed:** `shiftvoice/backend/app/guard.py`, `shiftvoice/backend/app/main.py`, `shiftvoice/backend/app/store/schema.sql`, `shiftvoice/backend/app/config.py`, `shiftvoice/backend/app/rag/search.py`, `shiftvoice/backend/app/tools/{log_handover,create_work_order,flag_safety_issue,save_knowledge_entry,registry}.py`

---

## 1. Durable Action Lifecycle & Startup Recovery
`ActionGuard` persists every proposed write in SQLite (`pending_actions` + `session_action_counts`):
- `PENDING` -> `PROCESSING` (atomic `BEGIN IMMEDIATE`, `lease_expires_at = now + 30s`, `attempt_count += 1`, `idempotency_key = f"idem-{pending_id}"`).
- `PROCESSING` -> `COMPLETED` (`completed_at`, `result_json`) or `FAILED` (`completed_at`, `error_text`).
- `CANCELLED` / `EXPIRED` on user rejection or 120s TTL timeout.
- **Startup Recovery (`main.py` `lifespan`):** Automatically invokes `get_action_guard().reconcile_stale_actions()` on startup to transition any stale `PROCESSING` rows (`lease_expires_at < now`) left by a previous crash into `FAILED` and decrement `session_action_counts`.
- **Concurrent Recovery Protection:** `recover_failed_action()` atomically claims `WHERE pending_id = ? AND session_id = ? AND status = 'FAILED'` inside `BEGIN IMMEDIATE` so concurrent recovery callers cannot both run (verified across 8 concurrent threads in `tests/test_guard_recovery.py`).

## 2. Schema Migration Compatibility
`ActionGuard._ensure_pending_table()` runs inside `BEGIN IMMEDIATE`, inspects `PRAGMA table_info(pending_actions)`, and executes `ALTER TABLE pending_actions ADD COLUMN ...` for any missing lifecycle columns (`test_legacy_pending_actions_table_migrates_via_alter_table` passed).

## 3. Idempotent Business Writes & Knowledge Index Recovery
- All 4 write tools (`log_handover`, `create_work_order`, `flag_safety_issue`, `save_knowledge_entry`) derive deterministic IDs from `idempotency_key`, use `INSERT OR IGNORE`, verify payload consistency against existing persisted rows (raising `ValueError` on conflicting payload reuse), and return the persisted record with `deduplicated=True`.
- **Knowledge Index Recovery:** `LocalKnowledgeSearch.add_entry()` checks for existing `kb#{entry_id}` in `self.meta` (preventing duplicate vectors), and `save_knowledge_entry()` always invokes `add_entry()` even when the SQLite row already exists—restoring the vector index if a crash occurred after SQLite commit but before indexing (`tests/test_knowledge_recovery.py`: `3 passed`).

## 4. Guarantees & Known Limitations
- **Guarantee:** Atomic single-winner lease claim per `PENDING`/`FAILED` action across threads/processes sharing SQLite, plus idempotent SQLite writes and recoverable vector indexing.
- **Limitation:** Business writes, `pending_actions` updates, and `embeddings.npz` updates are not coupled in a single distributed 2PC transaction; a crash between business commit and `COMPLETED` recording requires `reconcile_stale_actions()` + `recover_failed_action()` to reconcile.
