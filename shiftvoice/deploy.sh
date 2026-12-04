#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-shiftvoice}"
LIVE_MODEL="${LIVE_MODEL:-gemini-live-2.5-flash-native-audio}"
TEXT_MODEL="${TEXT_MODEL:-gemini-2.5-flash}"
EMBEDDING_MODEL="${EMBEDDING_MODEL:-gemini-embedding-001}"

gcloud run deploy "${SERVICE_NAME}" \
  --quiet \
  --source . \
  --project "${PROJECT_ID}" \
  --region "${REGION}" \
  --platform managed \
  --allow-unauthenticated \
  --port 8080 \
  --timeout 3600 \
  --session-affinity \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=true,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=${LIVE_MODEL},TEXT_MODEL=${TEXT_MODEL},EMBEDDING_MODEL=${EMBEDDING_MODEL},NOISE_FILTER=rnnoise"
