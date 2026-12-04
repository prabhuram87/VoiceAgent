# Google Secret Manager Setup & Rotation Runbook

## 1. Required Secrets
| Secret Name | Purpose | Required Modes |
|---|---|---|
| `SHIFTVOICE_DEMO_ACCESS_TOKEN` | Bearer/API token for fail-closed production auth | Always |
| `SHIFTVOICE_WS_TICKET_SECRET` | HMAC signing key for short-lived (`30s`) single-use WS tickets | Always |
| `SHIFTVOICE_CMMS_API_KEY` | Bearer/API credential for external CMMS REST calls | `CMMS_MODE=live` only |

## 2. Creating Secrets & Least-Privilege IAM
```bash
PROJECT_ID="YOUR_GCP_PROJECT_ID"
SA="shiftvoice-runtime@${PROJECT_ID}.iam.gserviceaccount.com"

# Create secrets (provide values via stdin, never command-line history or repo files)
gcloud secrets create SHIFTVOICE_DEMO_ACCESS_TOKEN --replication-policy="automatic" --project="${PROJECT_ID}"
gcloud secrets create SHIFTVOICE_WS_TICKET_SECRET --replication-policy="automatic" --project="${PROJECT_ID}"
gcloud secrets create SHIFTVOICE_CMMS_API_KEY --replication-policy="automatic" --project="${PROJECT_ID}"

# Grant Secret Accessor ONLY on the required secrets
for SEC in SHIFTVOICE_DEMO_ACCESS_TOKEN SHIFTVOICE_WS_TICKET_SECRET SHIFTVOICE_CMMS_API_KEY; do
  gcloud secrets add-iam-policy-binding "${SEC}" \
    --member="serviceAccount:${SA}" \
    --role="roles/secretmanager.secretAccessor" \
    --project="${PROJECT_ID}"
done
```

## 3. Version Pinning & Rotation Runbook
- `shiftvoice/deploy.sh` supports `DEMO_ACCESS_TOKEN_VERSION`, `WS_TICKET_SECRET_VERSION`, and `CMMS_API_KEY_VERSION` (`latest` or positive integer version `1`, `2`, ...).
- **Rotation steps:**
  1. Add a new secret version (`gcloud secrets versions add <SECRET> --data-file=-`).
  2. Pin the new version in `deploy.sh` (or redeploy with `:latest`), then verify `/health/ready` returns `200`.
  3. Disable/destroy old secret versions only after all active Cloud Run revisions have drained.
