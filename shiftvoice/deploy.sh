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

AUTH_FLAG="--no-allow-unauthenticated"
if [ "${ALLOW_UNAUTHENTICATED}" = "true" ]; then
  if [ -z "${DEMO_ACCESS_TOKEN}" ]; then
    echo "WARNING: ALLOW_UNAUTHENTICATED=true without DEMO_ACCESS_TOKEN exposes API/WS endpoints publicly." >&2
  fi
  AUTH_FLAG="--allow-unauthenticated"
fi

# Pin max-instances=1 because SQLite DB and WebSocket session state are local to the container.
# For multi-instance production, migrate store/db.py to Cloud SQL / Firestore and rag/search.py to Vertex AI Vector Search.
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
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=${LIVE_MODEL},TEXT_MODEL=${TEXT_MODEL},EMBEDDING_MODEL=${EMBEDDING_MODEL},NOISE_FILTER=rnnoise,CONFIRMATION_TTL_SECONDS=120,DEMO_ACCESS_TOKEN=${DEMO_ACCESS_TOKEN}"
