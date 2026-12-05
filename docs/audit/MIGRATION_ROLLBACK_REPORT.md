# Migration & Rollback Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. Migrations Added
- `shiftvoice/backend/app/store/migrations/0001_initial.sql` — Core relational tables, `sessions`, `pending_actions`, `cmms_outbox`, `ws_used_nonces`, `schema_migrations`.
- `shiftvoice/backend/app/store/migrations/0002_pgvector.sql` — `CREATE EXTENSION IF NOT EXISTS vector`, `knowledge_vectors` table, GIN FTS & equipment indexes.

## 2. Safety & Rollback Controls
- `PostgresStorageBackend.init_schema()` executes migrations inside a transaction and records applied versions in `schema_migrations`, ensuring idempotent re-runs (`test_postgres_storage_backend_live_integration` tests repeated `init_schema()`).
- SQLite demo mode (`STORAGE_BACKEND=sqlite`) remains untouched and non-destructive, enabling immediate Cloud Run revision rollback without data loss.
- **Local Verification:** DDL syntax & SQLite-incompatibility checks passed (`test_postgres_migration_sql_is_valid_and_free_of_sqlite_syntax`, `test_pgvector_migration_sql_and_reconnect_cross_owner_rejected`); live PostgreSQL migration execution runs in GitHub Actions `postgres-ci`.
