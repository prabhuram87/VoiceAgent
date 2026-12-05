# Cloud Run Multi-Instance Readiness Report

- **Base Commit SHA (`main`):** `367d9125370c56ce51b323bf33f59fe07c4c5749`
- **Branch:** `feature/complete-postgres-migration`

## 1. Deployment Profiles in `shiftvoice/deploy.sh`
- **Controlled Single-Instance Demo (`STORAGE_BACKEND=sqlite`, `MAX_INSTANCES=1`):** Ready for controlled demo; `deploy.sh` refuses `MAX_INSTANCES > 1` when `STORAGE_BACKEND=sqlite`.
- **Multi-Instance PostgreSQL Profile (`STORAGE_BACKEND=postgres`, `MAX_INSTANCES > 1`):**
  - Requires `CLOUD_SQL_INSTANCE` (`--add-cloudsql-instances`), `DATABASE_URL` from Secret Manager (`SHIFTVOICE_DATABASE_URL`), `SHIFTVOICE_DEMO_ACCESS_TOKEN`, `SHIFTVOICE_WS_TICKET_SECRET`, and (if `CMMS_MODE=live`) `SHIFTVOICE_CMMS_API_KEY`.
  - Readiness probe `/health/ready` validates the configured `StorageBackend` and vector backend (`PostgresPgvectorSearch.check_ready()` or `LocalKnowledgeSearch.meta`).

## 2. Dry-Run Validation
- `test_deploy_sh_multi_instance_requires_postgres_and_cloud_sql` in `tests/test_secret_manager_and_cloudrun.py`: **PASS**.
- **Readiness Decision:** Multi-instance Cloud Run deployment remains **NOT READY** until `postgres-ci` passes on GitHub Actions and Cloud SQL + `pgvector` are provisioned in GCP.
