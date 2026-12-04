# Cloud Run Persistence & Database Reliability Report

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Current Architecture Verified
- **SQLite & WAL (`shiftvoice/backend/app/store/db.py`):** Configures `PRAGMA busy_timeout=5000`, `PRAGMA journal_mode=WAL`, and `PRAGMA synchronous=NORMAL`. `init_db()` runs `schema.sql` (`CREATE TABLE IF NOT EXISTS`).
- **Startup Reconciliation (`shiftvoice/backend/app/main.py`):** Lifespan calls `validate_auth_config()`, `validate_cmms_config()`, `seed_database()`, `get_action_guard().reconcile_stale_actions()`, `reconcile_stale_outbox()`, and `get_search_backend()`.
- **Vector Index (`shiftvoice/backend/app/rag/search.py`):** Persists `embeddings.npz`, `.json` metadata, and `.info.json` alongside SQLite `knowledge_entries`; `save_knowledge_entry.py` re-indexes deterministically on retry if SQLite committed before index update.
- **Cloud Run Deployment (`shiftvoice/deploy.sh`):** Pins `--max-instances 1`, `--session-affinity`, `--timeout 3600`.

## 2. Persistence Guarantees vs. Limitations
- **Controlled Single-Instance Demo (SQLite + WAL):** Safe against single-process restarts *within* the same container filesystem, and recovers stale `PROCESSING` actions and stale `SYNCING` CMMS outbox leases on startup.
- **Cloud Run Container-Local Ephemerality:** Cloud Run container-local files (`data/shiftvoice.db`, `data/embeddings.npz`) are **NOT durable across instance replacement, scaling events, or new revisions**. `--session-affinity` is best-effort routing only.
- **Durable Multi-Instance Production Path:** Requires migrating `store/db.py`, `guard.py`, and `cmms/outbox.py` to Cloud SQL PostgreSQL (and managing vector search via Vertex AI Vector Search or pgvector), plus GCS/managed backup & restore. No unverified SQLite->Postgres migration was performed in this sprint.

## 3. Tests & Verification
- Existing migration, knowledge-index recovery, multiprocess concurrency, `ActionGuard` recovery, and CMMS outbox lease recovery tests all pass in offline pytest.
