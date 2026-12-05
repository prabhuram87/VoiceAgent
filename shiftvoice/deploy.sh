#!/usr/bin/env bash
set -euo pipefail

DRY_RUN="${DRY_RUN:-false}"
if [ "${1:-}" = "--dry-run" ]; then
  DRY_RUN="true"
fi

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-shiftvoice}"
SERVICE_ACCOUNT="${SERVICE_ACCOUNT:-shiftvoice-runtime@${PROJECT_ID}.iam.gserviceaccount.com}"

LIVE_MODEL="${LIVE_MODEL:-gemini-live-2.5-flash-native-audio}"
TEXT_MODEL="${TEXT_MODEL:-gemini-2.5-flash}"
EMBEDDING_MODEL="${EMBEDDING_MODEL:-gemini-embedding-001}"
ALLOW_UNAUTHENTICATED="${ALLOW_UNAUTHENTICATED:-false}"
CORS_ALLOWED_ORIGINS="${CORS_ALLOWED_ORIGINS:-https://shiftvoice-929502934701.us-central1.run.app}"
CMMS_MODE="${CMMS_MODE:?Set CMMS_MODE explicitly to disabled, sandbox, or live}"
CMMS_BASE_URL="${CMMS_BASE_URL:-}"
STORAGE_BACKEND="${STORAGE_BACKEND:-sqlite}"
MAX_INSTANCES="${MAX_INSTANCES:-1}"
CLOUD_SQL_INSTANCE="${CLOUD_SQL_INSTANCE:-}"
DATABASE_URL_SECRET="${DATABASE_URL_SECRET:-SHIFTVOICE_DATABASE_URL}"
DATABASE_URL_VERSION="${DATABASE_URL_VERSION:-latest}"

# Secret Manager secret names & versions (values are NEVER passed in env vars or printed)
DEMO_ACCESS_TOKEN_SECRET="${DEMO_ACCESS_TOKEN_SECRET:-SHIFTVOICE_DEMO_ACCESS_TOKEN}"
DEMO_ACCESS_TOKEN_VERSION="${DEMO_ACCESS_TOKEN_VERSION:-latest}"
WS_TICKET_SECRET_NAME="${WS_TICKET_SECRET_NAME:-SHIFTVOICE_WS_TICKET_SECRET}"
WS_TICKET_SECRET_VERSION="${WS_TICKET_SECRET_VERSION:-latest}"
CMMS_API_KEY_SECRET="${CMMS_API_KEY_SECRET:-SHIFTVOICE_CMMS_API_KEY}"
CMMS_API_KEY_VERSION="${CMMS_API_KEY_VERSION:-latest}"

validate_secret_ref() {
  local name="$1"
  local ver="$2"
  if [[ ! "${name}" =~ ^[A-Za-z_][A-Za-z0-9_-]*$ ]]; then
    echo "ERROR: Invalid Secret Manager secret name '${name}'." >&2
    exit 1
  fi
  if [[ ! "${ver}" =~ ^(latest|[1-9][0-9]*)$ ]]; then
    echo "ERROR: Invalid Secret Manager secret version '${ver}' for '${name}'." >&2
    exit 1
  fi
}

case "${CMMS_MODE}" in
  disabled|sandbox|live) ;;
  *)
    echo "ERROR: Invalid CMMS_MODE '${CMMS_MODE}'. Must be disabled, sandbox, or live." >&2
    exit 1
    ;;
esac

if [ "${CORS_ALLOWED_ORIGINS}" = "*" ]; then
  echo "ERROR: Wildcard CORS_ALLOWED_ORIGINS='*' is forbidden in production." >&2
  exit 1
fi

validate_secret_ref "${DEMO_ACCESS_TOKEN_SECRET}" "${DEMO_ACCESS_TOKEN_VERSION}"
validate_secret_ref "${WS_TICKET_SECRET_NAME}" "${WS_TICKET_SECRET_VERSION}"

SECRETS_ARG="DEMO_ACCESS_TOKEN=${DEMO_ACCESS_TOKEN_SECRET}:${DEMO_ACCESS_TOKEN_VERSION},WS_TICKET_SECRET=${WS_TICKET_SECRET_NAME}:${WS_TICKET_SECRET_VERSION}"
REQUIRED_SECRETS=("${DEMO_ACCESS_TOKEN_SECRET}" "${WS_TICKET_SECRET_NAME}")

if [ "${CMMS_MODE}" = "live" ]; then
  if [ -z "${CMMS_BASE_URL}" ]; then
    echo "ERROR: CMMS_MODE=live requires CMMS_BASE_URL." >&2
    exit 1
  fi
  validate_secret_ref "${CMMS_API_KEY_SECRET}" "${CMMS_API_KEY_VERSION}"
  SECRETS_ARG="${SECRETS_ARG},CMMS_API_KEY=${CMMS_API_KEY_SECRET}:${CMMS_API_KEY_VERSION}"
  REQUIRED_SECRETS+=("${CMMS_API_KEY_SECRET}")
fi

if [ "${STORAGE_BACKEND}" = "sqlite" ] && [ "${MAX_INSTANCES}" -gt 1 ]; then
  echo "ERROR: Refusing MAX_INSTANCES=${MAX_INSTANCES} with STORAGE_BACKEND=sqlite. Use STORAGE_BACKEND=postgres for multi-instance Cloud Run." >&2
  exit 1
fi

CLOUD_SQL_ARGS=()
if [ "${STORAGE_BACKEND}" = "postgres" ]; then
  if [ -z "${CLOUD_SQL_INSTANCE}" ]; then
    echo "ERROR: STORAGE_BACKEND=postgres requires CLOUD_SQL_INSTANCE (project:region:instance)." >&2
    exit 1
  fi
  validate_secret_ref "${DATABASE_URL_SECRET}" "${DATABASE_URL_VERSION}"
  SECRETS_ARG="${SECRETS_ARG},DATABASE_URL=${DATABASE_URL_SECRET}:${DATABASE_URL_VERSION}"
  REQUIRED_SECRETS+=("${DATABASE_URL_SECRET}")
  CLOUD_SQL_ARGS+=(--add-cloudsql-instances "${CLOUD_SQL_INSTANCE}")
fi

AUTH_FLAG="--no-allow-unauthenticated"
if [ "${ALLOW_UNAUTHENTICATED}" = "true" ]; then
  if [ -z "${DEMO_ACCESS_TOKEN_SECRET}" ]; then
    echo "ERROR: Refusing ALLOW_UNAUTHENTICATED=true without DEMO_ACCESS_TOKEN_SECRET." >&2
    exit 1
  fi
  AUTH_FLAG="--allow-unauthenticated"
fi

ENV_VARS_ARG="ENVIRONMENT=production,ALLOW_DEV_AUTH_BYPASS=false,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=${LIVE_MODEL},TEXT_MODEL=${TEXT_MODEL},EMBEDDING_MODEL=${EMBEDDING_MODEL},REQUIRE_VERTEX_EMBEDDINGS=true,NOISE_FILTER=spectral-gate,CONFIRMATION_TTL_SECONDS=120,ACTION_LEASE_SECONDS=30,STORAGE_BACKEND=${STORAGE_BACKEND},CMMS_MODE=${CMMS_MODE},CMMS_BASE_URL=${CMMS_BASE_URL},CORS_ALLOWED_ORIGINS=${CORS_ALLOWED_ORIGINS}"

if [ "${DRY_RUN}" = "true" ]; then
  echo "DRY_RUN: service=${SERVICE_NAME} project=${PROJECT_ID} region=${REGION} sa=${SERVICE_ACCOUNT}"
  echo "DRY_RUN: auth=${AUTH_FLAG} cmms_mode=${CMMS_MODE}"
  echo "DRY_RUN: --set-secrets=${SECRETS_ARG}"
  echo "DRY_RUN: --set-env-vars=${ENV_VARS_ARG}"
  exit 0
fi

# Verify runtime service account exists and secrets are accessible without exposing values
gcloud iam service-accounts describe "${SERVICE_ACCOUNT}" --project="${PROJECT_ID}" >/dev/null
for sec in "${REQUIRED_SECRETS[@]}"; do
  gcloud secrets describe "${sec}" --project="${PROJECT_ID}" >/dev/null
  if ! gcloud secrets get-iam-policy "${sec}" --project="${PROJECT_ID}" --format="value(bindings.members)" | grep -q "${SERVICE_ACCOUNT}"; then
    echo "ERROR: Service account '${SERVICE_ACCOUNT}' lacks Secret Manager IAM binding on '${sec}'." >&2
    exit 1
  fi
done

# Pin max-instances=1 for SQLite demo mode; multi-instance requires Cloud SQL PostgreSQL + durable vector store.
gcloud run deploy "${SERVICE_NAME}" \
  --quiet \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --platform managed \
  --service-account "${SERVICE_ACCOUNT}" \
  "${AUTH_FLAG}" \
  --port 8080 \
  --timeout 3600 \
  --session-affinity \
  --max-instances "${MAX_INSTANCES}" \
  "${CLOUD_SQL_ARGS[@]}" \
  --set-secrets "${SECRETS_ARG}" \
  --set-env-vars "${ENV_VARS_ARG}"

SERVICE_URL="$(gcloud run services describe "${SERVICE_NAME}" --project="${PROJECT_ID}" --region="${REGION}" --format='value(status.url)')"
echo "Deployed ${SERVICE_NAME} -> ${SERVICE_URL}"
curl -fsS "${SERVICE_URL}/health/ready" >/dev/null && echo "Readiness check PASSED: ${SERVICE_URL}/health/ready"
