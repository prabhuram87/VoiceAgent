# Final Storage Migration & Multi-Instance Readiness

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`
- **PR Target:** `main` (not auto-merged)

## 1. Explicit Production Readiness Decision
- **Single-Instance Controlled Demo (`STORAGE_BACKEND=sqlite`, `MAX_INSTANCES=1`):** **READY FOR CONTROLLED DEMO**.
- **Multi-Instance PostgreSQL + `pgvector` Production (`STORAGE_BACKEND=postgres`):** **NOT READY** — All application persistence paths, `ActionGuard`, `cmms_outbox`, `auth`, `main.py`, `tools/*`, and `PostgresPgvectorSearch` (`0001_initial.sql`, `0002_pgvector.sql`) are implemented and wired into `postgres-ci` (`pgvector/pgvector:pg16`), but **live PostgreSQL + `pgvector` execution was SKIPPED locally** (no local PostgreSQL server or `psycopg` in `.venv`) and Cloud SQL + `pgvector` have not yet been provisioned.

## 2. Release Gate Summary

| Check | Outcome | Exact Details |
|---|---|---|
| Direct SQLite Call-Site Audit | **PASS** | `0` direct `sqlite3`/`get_connection()` calls remain in `main.py`, `guard.py`, `auth.py`, `cmms/*`, `tools/*`, `seed.py` |
| `node --check frontend/app.js` | **PASS** | Exit code `0` |
| Offline `pytest -m "not vertex_integration"` | **PASS** | `135 passed, 1 skipped, 7 deselected in 7.58s` |
| `eval.run_eval --component-only` (Vertex AI) | **PASS** | `50/50 (100.0%)`, `p50=2415.42ms`, `p95=2817.81ms` |
| Live PostgreSQL & `pgvector` Integration | **SKIPPED locally** | Configured in GitHub Actions `postgres-ci` (`pgvector/pgvector:pg16`) |
| Gemini Live Evaluation (`eval/agent_report.md`) | **NOT RE-RUN on this branch** | Latest `main` report (`2026-12-04T16:55:54Z`): `13/15 (86.7%)`, `p50=4586.28ms`, `p95=7828.35ms` (`X01` TimeoutError, `C01-confirm` Turn-1 stochasticity) |
| ADK `InMemoryRunner` Evaluation | **NOT RUN** | `gemini-2.5-flash` returns `404 NOT_FOUND` on `buildwithgemini-516708` (`us-central1`) |
