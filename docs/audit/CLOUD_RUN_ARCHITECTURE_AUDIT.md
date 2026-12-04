# Cloud Run & Database Reliability Audit — ShiftVoice

**Branch:** `feature/production-hardening`  
**Audit Scope:** `shiftvoice/backend/app/store/db.py`, `schema.sql`, `guard.py`, `deploy.sh`, `Dockerfile`

---

## 1. SQLite Hardening & Local Filesystem Assumptions
- **SQLite WAL Mode (`db.py:get_connection`):** Enabled `PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;` with `timeout=10.0` so concurrent processes/threads serialize cleanly without `database is locked`.
- **Local Filesystem Assumptions:** `data/shiftvoice.db` (handovers, work orders, safety notices, knowledge entries, audit log, `pending_actions`, `session_action_counts`, `ws_ticket_nonces`), `data/embeddings.npz` + `embeddings.json` + `embeddings_info.json`, and `data/glossary.json` are stored on the container's ephemeral filesystem.

## 2. Cloud Run Deployment Strategy & Limitations
- **Single-Instance Pinning (`deploy.sh`):** `--max-instances 1` + `--session-affinity` + `ENVIRONMENT=production` + `REQUIRE_VERTEX_EMBEDDINGS=true` + `--no-allow-unauthenticated` default (refuses `ALLOW_UNAUTHENTICATED=true` if `DEMO_ACCESS_TOKEN` is empty).
- **Session Affinity Limitation:** Cloud Run `--session-affinity` is best-effort routing only and **does not** guarantee durable in-memory WebSocket state across container restarts, scale-to-zero, or revision rollouts.
- **Startup Recovery:** `main.py:lifespan` runs `ActionGuard.reconcile_stale_actions()` on startup inside `BEGIN IMMEDIATE` to transition expired `PROCESSING` leases to `FAILED` safely.

## 3. Multi-Instance Migration Path (Cloud SQL PostgreSQL) & Rollback Plan
- **When to Migrate:** Required before raising `--max-instances > 1`.
- **Migration Path:** Replace `store/db.py` `sqlite3` connections with Cloud SQL PostgreSQL (`psycopg` + `cloud-sql-python-connector`), keeping `ActionGuard`'s `BEGIN IMMEDIATE` -> `SELECT ... FOR UPDATE` state transitions, and replace `LocalKnowledgeSearch` with Vertex AI Vector Search / pgvector.
- **Rollback Plan:** Keep `schema.sql` / SQLite adapter behind `DB_BACKEND=sqlite|postgres`; rollback by pinning `--max-instances 1` and reverting `DB_BACKEND=sqlite` on the previous Cloud Run revision (`gcloud run services update-traffic --to-revisions=...`).
