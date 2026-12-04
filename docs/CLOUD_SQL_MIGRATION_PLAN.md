# Cloud SQL PostgreSQL Migration Plan

## 1. Current Status
- **Storage Abstraction Implemented:** `shiftvoice/backend/app/store/storage.py` (`StorageBackend` Protocol, `SQLiteStorageBackend`, `PostgresStorageBackend`).
- **PostgreSQL Schema & Migrations:** `shiftvoice/backend/app/store/migrations/0001_initial.sql` (version-tracked via `schema_migrations`).
- **Dependencies:** `shiftvoice/requirements-postgres.txt` (`psycopg[binary]>=3.2.0`).
- **Local Verification Status:** SQLite backend and PostgreSQL DDL syntax checks pass locally; **live PostgreSQL execution is NOT VERIFIED locally** (no `postgres`/`psycopg` in local `.venv`) and is wired to run in GitHub Actions `postgres-ci`. **PostgreSQL production deployment is marked NOT READY until `postgres-ci` passes and Cloud SQL is provisioned.**

## 2. Row-Level Locking & Transaction Mapping
| Operation | SQLite Demo (`SQLiteStorageBackend`) | PostgreSQL (`PostgresStorageBackend`) |
|---|---|---|
| `ActionGuard` claim | `BEGIN IMMEDIATE` + conditional `UPDATE ... WHERE status='PENDING'` | Transactional `UPDATE ... WHERE status='PENDING'` |
| `cmms_outbox` claim | `BEGIN IMMEDIATE` + conditional `UPDATE` | `SELECT ... FOR UPDATE SKIP LOCKED` + `UPDATE ... RETURNING` |
| WS ticket nonce | `INSERT` + `sqlite3.IntegrityError` | `INSERT ... ON CONFLICT (nonce) DO NOTHING` |
| Session ownership | `sessions` table (`ON CONFLICT DO UPDATE`) | `sessions` table (`ON CONFLICT DO UPDATE`) |

## 3. Migration & Rollback Procedure
1. Provision Cloud SQL PostgreSQL 16 + private VPC connector / Cloud SQL Auth Proxy.
2. Run `STORAGE_BACKEND=postgres DATABASE_URL=... python -c "from backend.app.store.storage import get_storage_backend; get_storage_backend().init_schema()"`.
3. Export seed/historical data from SQLite to JSON/CSV and import idempotently (`ON CONFLICT DO NOTHING`).
4. **Rollback:** Keep `STORAGE_BACKEND=sqlite` revision available in Cloud Run; do not drop SQLite snapshots until Cloud SQL soak testing completes.
