#!/usr/bin/env bash
# One-shot deploy of Talkeep to Cloud Run from Google Cloud Shell.
# Usage:  ./deploy.sh                 (first deploy, scale to zero when idle)
#         MIN_INSTANCES=1 ./deploy.sh (keep one warm instance during the demo / judging)
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-$(gcloud config get-value project 2>/dev/null)}"
REGION="${REGION:-asia-south1}"            # Mumbai: Cloud Run + gemini-3.8-live both served here
SERVICE="${SERVICE:-talkeep}"
MIN_INSTANCES="${MIN_INSTANCES:-0}"
LIVE_MODEL="${LIVE_MODEL:-gemini-3.8-live}"
CURATE_MODEL="${CURATE_MODEL:-gemini-3.8-flash}"

if [[ -z "$PROJECT_ID" ]]; then
  echo "No project set. Run: gcloud config set project YOUR_PROJECT_ID" >&2
  exit 1
fi
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
echo "Project $PROJECT_ID ($PROJECT_NUMBER), region $REGION, service account $SA"

echo "1/3 Enabling APIs (first time takes ~1 min)"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com aiplatform.googleapis.com --project "$PROJECT_ID"

echo "2/3 Granting the compute service account build + Gemini access"
for ROLE in roles/run.builder roles/serviceusage.serviceUsageConsumer roles/aiplatform.user; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${SA}" --role="$ROLE" --condition=None --quiet >/dev/null
done

echo "3/3 Building and deploying (3-5 min)"
# max-instances 1: the prototype keeps state in one SQLite file per instance.
# timeout 3600: a voice session is one long WebSocket request (Cloud Run max is 60 min).
gcloud run deploy "$SERVICE" --source . --project "$PROJECT_ID" --region "$REGION" \
  --no-invoker-iam-check \
  --timeout=3600 --concurrency=20 --min-instances="$MIN_INSTANCES" --max-instances=1 \
  --cpu=1 --memory=512Mi --cpu-boost \
  --set-env-vars="GOOGLE_GENAI_USE_VERTEXAI=True,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=${REGION},LIVE_MODEL=${LIVE_MODEL},CURATE_MODEL=${CURATE_MODEL}" \
  --quiet

URL="$(gcloud run services describe "$SERVICE" --project "$PROJECT_ID" --region "$REGION" --format='value(status.url)')"
echo
echo "Live at:      $URL"
echo "Family view:  $URL/family"
echo "Health check: $(curl -s "$URL/healthz")"
