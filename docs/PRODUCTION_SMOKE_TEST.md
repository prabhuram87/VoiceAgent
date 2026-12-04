# Production Smoke Test Runbook

## 1. Pre-Deploy Dry Run
```bash
cd shiftvoice
DRY_RUN=true GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID CMMS_MODE=sandbox ./deploy.sh
```
Verify `--set-secrets` contains `SHIFTVOICE_DEMO_ACCESS_TOKEN` and `SHIFTVOICE_WS_TICKET_SECRET`, and `--set-env-vars` contains zero secret values.

## 2. Health & Readiness Probes
```bash
SERVICE_URL="https://YOUR_SERVICE_URL"

# Liveness
curl -fsS "${SERVICE_URL}/health/live"

# Readiness (validates auth config, CMMS config, DB, outbox, search index without exposing secrets)
curl -fsS "${SERVICE_URL}/health/ready"
```

## 3. Authenticated API & WebSocket Ticket Check
```bash
# Obtain token from Secret Manager out-of-band; never log it
curl -fsS -X POST "${SERVICE_URL}/api/ws-ticket" \
  -H "Authorization: Bearer ${DEMO_ACCESS_TOKEN}"
```

## 4. ADK Model Access Check
```bash
PYTHONPATH=. .venv/bin/python -m backend.app.tools.registry --check-adk
```
