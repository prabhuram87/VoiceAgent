#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-shiftvoice}"
LIVE_MODEL="${LIVE_MODEL:-gemini-live-2.5-flash-native-audio}"
TEXT_MODEL="${TEXT_MODEL:-gemini-2.5-flash}"
EMBEDDING_MODEL="${EMBEDDING_MODEL:-gemini-embedding-001}"
ALLOW_UNAUTHENTICATED="${ALLOW_UNAUTHENTICATED:-false}"
DEMO_ACCESS_TOKEN="${DEMO_ACCESS_TOKEN:-}"
WS_TICKET_SECRET="${WS_TICKET_SECRET:-}"
CORS_ALLOWED_ORIGINS="${CORS_ALLOWED_ORIGINS:-https://shiftvoice-929502934701.us-central1.run.app}"
CMMS_MODE="${CMMS_MODE:?Set CMMS_MODE explicitly to disabled, sandbox, or live}"
CMMS_BASE_URL="${CMMS_BASE_URL:-}"
CMMS_API_KEY="${CMMS_API_KEY:-}"

case "${CMMS_MODE}" in
  disabled|sandbox|live) ;;
  *)
    echo "ERROR: Invalid CMMS_MODE '${CMMS_MODE}'. Must be disabled, sandbox, or live." >&2
    exit 1
    ;;
esac

if [ "${CMMS_MODE}" = "live" ]; then
  if [ -z "${CMMS_BASE_URL}" ] || [ -z "${CMMS_API_KEY}" ]; then
    echo "ERROR: CMMS_MODE=live requires both CMMS_BASE_URL and CMMS_API_KEY." >&2
    exit 1
  fi
fi

AUTH_FLAG="--no-allow-unauthenticated"
if [ "${ALLOW_UNAUTHENTICATED}" = "true" ]; then
  if [ -z "${DEMO_ACCESS_TOKEN}" ]; then
    echo "ERROR: Refusing ALLOW_UNAUTHENTICATED=true without DEMO_ACCESS_TOKEN in production." >&2
    exit 1
  fi
  AUTH_FLAG="--allow-unauthenticated"
fi

# Pin max-instances=1 because SQLite DB and WebSocket session state are local to the container.
# Note: --session-affinity is best-effort routing only and does NOT guarantee durable state across restarts.
# For multi-instance production, migrate store/db.py to Cloud SQL PostgreSQL and rag/search.py to Vertex AI Vector Search.
gcloud run deploy "${SERVICE_NAME}" \
  --quiet \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --platform managed \
  "${AUTH_FLAG}" \
  --port 8080 \
  --timeout 3600 \
  --session-affinity \
  --max-instances 1 \
  --set-env-vars "ENVIRONMENT=production,ALLOW_DEV_AUTH_BYPASS=false,GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=${LIVE_MODEL},TEXT_MODEL=${TEXT_MODEL},EMBEDDING_MODEL=${EMBEDDING_MODEL},REQUIRE_VERTEX_EMBEDDINGS=true,NOISE_FILTER=spectral-gate,CONFIRMATION_TTL_SECONDS=120,ACTION_LEASE_SECONDS=30,CMMS_MODE=${CMMS_MODE},CMMS_BASE_URL=${CMMS_BASE_URL},CMMS_API_KEY=${CMMS_API_KEY},DEMO_ACCESS_TOKEN=${DEMO_ACCESS_TOKEN},WS_TICKET_SECRET=${WS_TICKET_SECRET},CORS_ALLOWED_ORIGINS=${CORS_ALLOWED_ORIGINS}"
