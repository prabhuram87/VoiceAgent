# Production Deployment, Secret Management & Durable Storage Readiness

- **Base Commit SHA (`main`):** `9d274772693ec8ca06b820d0fb9aa76c0946247e`
- **Branch:** `feature/production-deployment-hardening`
- **PR Target:** `main` (not auto-merged)

## 1. Explicit Production Readiness Decision
- **Single-Instance Controlled Demo (Cloud Run + Secret Manager + SQLite WAL, `--max-instances 1`):** **READY FOR CONTROLLED DEMO**, provided `SHIFTVOICE_DEMO_ACCESS_TOKEN`, `SHIFTVOICE_WS_TICKET_SECRET`, and (if `CMMS_MODE=live`) `SHIFTVOICE_CMMS_API_KEY` are provisioned in Google Secret Manager and container-local ephemerality across instance replacement is accepted.
- **Multi-Instance / Durable PostgreSQL Production (`STORAGE_BACKEND=postgres`):** **NOT READY** — `StorageBackend` + `PostgresStorageBackend` + `0001_initial.sql` + `postgres-ci` GitHub Actions job are implemented, but live PostgreSQL execution was **NOT VERIFIED locally** (no `postgres`/`psycopg` in local `.venv`) and Cloud SQL + `pgvector` have not yet been provisioned.

## 2. Verification Summary

| Check | Outcome | Exact Results |
|---|---|---|
| `node --check frontend/app.js` | **PASS** | Exit code `0` |
| `pytest -v -m "not vertex_integration"` | **PASS** | Executed after all code edits (`test_postgres_storage_backend_live_integration` skipped locally because `POSTGRES_TEST_URL` is unset) |
| `tests/test_secret_manager_and_cloudrun.py` | **PASS** | `4/4` passed (`deploy.sh --dry-run` Secret Manager validation, `/health/live`, `/health/ready`, zero secret leakage) |
| `tests/test_storage_and_sessions.py` | **3 PASS, 1 SKIPPED** | SQLite sessions/nonces, PostgreSQL `0001_initial.sql` DDL validation, durable session ownership passed; live PG test skipped locally (wired in `postgres-ci`) |
| `eval.run_eval --component-only` (Vertex AI) | **PASS** | `50/50 (100.0%)`, `ADV02` **PASS** (`p50=2415.67ms`, `p95=2929.9ms`) |
| `eval.run_eval --agent-only` (Gemini Live) | **13/15 (86.7%)** | `p50=4586.28ms` (down from `4633.73ms`), `p95=7828.35ms` (down from `8961.45ms`); `X01` hit transient `TimeoutError`, `C01-confirm` exhibited Turn-1 stochasticity (`t1=[] t2=['propose_action']`) |
| `eval.run_eval --agent-only` (ADK `InMemoryRunner`) | **NOT RUN** | `gemini-2.5-flash` returned `404 NOT_FOUND` on `buildwithgemini-516708` (`us-central1`) |

## 3. Deliverables Produced
- [docs/PRODUCTION_DEPLOYMENT_GUIDE.md](../PRODUCTION_DEPLOYMENT_GUIDE.md)
- [docs/SECRET_MANAGER_SETUP.md](../SECRET_MANAGER_SETUP.md)
- [docs/CLOUD_SQL_MIGRATION_PLAN.md](../CLOUD_SQL_MIGRATION_PLAN.md)
- [docs/VECTOR_STORAGE_DECISION.md](../VECTOR_STORAGE_DECISION.md)
- [docs/SESSION_SCALING_DESIGN.md](../SESSION_SCALING_DESIGN.md)
- [docs/PRODUCTION_SMOKE_TEST.md](../PRODUCTION_SMOKE_TEST.md)
- [docs/audit/PRODUCTION_DEPLOYMENT_READINESS.md](./PRODUCTION_DEPLOYMENT_READINESS.md)
