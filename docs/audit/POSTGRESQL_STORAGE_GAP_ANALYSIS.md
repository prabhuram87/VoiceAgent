# PostgreSQL Storage Gap Analysis (Phase 0 Baseline)

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`
- **Baseline Offline Pytest:** `133 passed, 1 skipped, 7 deselected in 7.39s`

## Complete `sqlite3` / `get_connection()` Call-Site Inventory

| Module | Call Sites | Current Persistence | Target Migration |
|---|---|---|---|
| `backend/app/auth.py` | Lines 11, 193, 212 (`ws_used_nonces`) | Direct `get_connection()` + `sqlite3.IntegrityError` | Route via `StorageBackend.consume_ws_nonce()` |
| `backend/app/main.py` | Lines 214 (`/health/ready`), 268 (`/api/floor-state`) | Direct `get_connection()` | Route via `StorageBackend.check_readiness()` & `get_floor_state()` |
| `backend/app/guard.py` | 13 `get_connection()` sites (`pending_actions`, `session_action_counts`) | Direct SQLite `BEGIN IMMEDIATE` | Route via `StorageBackend` pending-action repository methods |
| `backend/app/cmms/outbox.py` | 9 `get_connection()` sites (`cmms_outbox`) | Direct SQLite `BEGIN IMMEDIATE` | Route via `StorageBackend` outbox repository methods |
| `backend/app/cmms/sandbox.py` | 3 `get_connection()` sites (`cmms_sandbox_mirror`) | Direct SQLite | Route via `StorageBackend` sandbox-mirror methods |
| `backend/app/tools/create_work_order.py` | Line 27 (`work_orders`) | Direct `get_connection()` | Route via `StorageBackend.insert_work_order()` |
| `backend/app/tools/log_handover.py` | Line 32 (`handovers`) | Direct `get_connection()` | Route via `StorageBackend.insert_handover()` |
| `backend/app/tools/flag_safety_issue.py` | Line 27 (`safety_notices`) | Direct `get_connection()` | Route via `StorageBackend.insert_safety_notice()` |
| `backend/app/tools/save_knowledge_entry.py` | Line 29 (`knowledge_entries`) | Direct `get_connection()` | Route via `StorageBackend.insert_knowledge_entry()` |
| `backend/app/tools/check_spare_stock.py` | Line 12 (`stock`) | Direct `get_connection()` | Route via `StorageBackend.get_spare_stock()` |
| `backend/app/tools/get_briefing.py` | Line 14 (`handovers`, `work_orders`) | Direct `get_connection()` | Route via `StorageBackend.get_briefing_items()` |
| `backend/app/store/db.py` & `seed.py` | `equipment_exists`, `log_audit`, `seed_database` | Direct `sqlite3` / `get_connection()` | Keep SQLite adapter in `db.py`; dispatch via `StorageBackend` |
| `backend/app/rag/search.py` | Lines 8, 244, 281 (`:memory:` FTS5) + `embeddings.npz` | Local `.npz` + `.json` + `:memory:` FTS5 | Add `PostgresPgvectorSearch` (`0002_pgvector.sql`) for `postgres` mode |
