# ShiftVoice Production Deployment Guide

## 1. Prerequisites
- GCP Project with Cloud Run, Artifact Registry, Secret Manager, and Vertex AI APIs enabled.
- Dedicated Cloud Run runtime service account (e.g. `shiftvoice-runtime@PROJECT_ID.iam.gserviceaccount.com`) with **least-privilege** IAM:
  - `roles/aiplatform.user` (for `gemini-live-2.5-flash-native-audio` and `gemini-embedding-001`)
  - `roles/secretmanager.secretAccessor` **scoped to required ShiftVoice secrets only** (no project-wide `Owner` or `Editor`)

## 2. Secret Manager Setup
See [SECRET_MANAGER_SETUP.md](./SECRET_MANAGER_SETUP.md) for creating `SHIFTVOICE_DEMO_ACCESS_TOKEN`, `SHIFTVOICE_WS_TICKET_SECRET`, and (for `CMMS_MODE=live`) `SHIFTVOICE_CMMS_API_KEY`.

## 3. Deploy Command
```bash
cd shiftvoice
chmod +x deploy.sh

# Sandbox CMMS demo mode (no external CMMS credentials required):
GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID \
CMMS_MODE=sandbox \
./deploy.sh

# Live CMMS mode (requires CMMS_BASE_URL and SHIFTVOICE_CMMS_API_KEY secret):
GOOGLE_CLOUD_PROJECT=YOUR_GCP_PROJECT_ID \
CMMS_MODE=live \
CMMS_BASE_URL=https://cmms.example.com \
./deploy.sh
```

## 4. Dry-Run Verification
Run `DRY_RUN=true GOOGLE_CLOUD_PROJECT=test-project CMMS_MODE=sandbox ./deploy.sh` to validate `--set-secrets`, `--set-env-vars`, CORS restrictions, and service account flags without deploying.
