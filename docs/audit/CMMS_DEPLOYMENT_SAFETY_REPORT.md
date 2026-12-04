# CMMS Deployment Safety Report

- **Base Commit SHA:** `d2befe87b26dabd0868189157f8b5a49a5e7ae8d`
- **Branch:** `feature/agent-reliability-cmms-recovery`

## 1. Root Cause
- `Settings.cmms_mode` previously defaulted to `"sandbox"` in all environments, and `shiftvoice/deploy.sh` did not configure `CMMS_MODE`.
- `process_outbox_once()` accepted `provider_mode` overrides that could reroute existing queued items if `CMMS_MODE` changed.
- `frontend/app.js` did not surface a clear distinction between local SQLite commits (`LOCAL_COMMITTED`), pending external sync (`SYNC_PENDING`/`RETRY_PENDING`), `SYNCED`, and `FAILED_REQUIRES_REVIEW`.

## 2. Fix Implemented
- **`shiftvoice/backend/app/config.py`:** `cmms_mode` defaults to `""` (`sandbox` only auto-selected when `ENVIRONMENT != production`). Added `validate_cmms_config()` (called in `main.py` lifespan) requiring explicit `CMMS_MODE` in `{"disabled", "sandbox", "live"}` in production, and requiring valid `CMMS_BASE_URL` (`http://`/`https://`) + non-empty `CMMS_API_KEY` when `CMMS_MODE=live` without ever printing secrets.
- **`shiftvoice/deploy.sh`:** Requires `CMMS_MODE` explicitly (`disabled`, `sandbox`, or `live`), validates `CMMS_BASE_URL` and `CMMS_API_KEY` for `live` mode without echoing credentials, and passes `CMMS_MODE`, `CMMS_BASE_URL`, `CMMS_API_KEY` to Cloud Run.
- **`shiftvoice/backend/app/main.py`:** `/health` exposes `"cmms_mode"` without exposing URLs or secrets.
- **`shiftvoice/backend/app/cmms/outbox.py`:** Enforces provider-mode pinning in `process_outbox_once()`; queued items whose `provider_mode` does not match the active mode transition to `FAILED_REQUIRES_REVIEW` rather than silently rerouting.
- **`shiftvoice/frontend/app.js`:** Added `formatCmmsStatus()` to `addActionLog()` so local commits are never misrepresented as confirmed external work orders.

## 3. Tests & Verification
- `test_cmms_deployment_config_validation_and_provider_pinning` in `shiftvoice/tests/test_cmms_recovery_and_deploy.py`: **PASS** (tested missing `CMMS_MODE` in production, explicit `sandbox`, `disabled`, `live` with missing URL/key, valid `live`, and provider-mode mismatch pinning).
- `node --check shiftvoice/frontend/app.js`: **PASS**.
