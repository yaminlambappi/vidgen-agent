#!/usr/bin/env bash
set -euo pipefail

: "${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
: "${GCS_BUCKET:?Set GCS_BUCKET}"
: "${VIDGEN_API_KEY_SECRET:?Set VIDGEN_API_KEY_SECRET to the Secret Manager secret name}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SERVICE="${CLOUD_RUN_SERVICE:-vidgen-api}"
WORKER="${PROMO_WORKER_JOB:-vidgen-promo-worker}"
REPOSITORY="${ARTIFACT_REGISTRY_REPOSITORY:-vidgen}"
IMAGE="${REGION}-docker.pkg.dev/${GOOGLE_CLOUD_PROJECT}/${REPOSITORY}/vidgen:$(git rev-parse --short HEAD)"
SA="${SERVICE_ACCOUNT_EMAIL:-vidgen-runner@${GOOGLE_CLOUD_PROJECT}.iam.gserviceaccount.com}"

common="GOOGLE_CLOUD_PROJECT=${GOOGLE_CLOUD_PROJECT},GOOGLE_CLOUD_LOCATION=${REGION},GCS_BUCKET=${GCS_BUCKET},PROMO_WORKER_JOB=${WORKER},FILM_MODE=${FILM_MODE:-simulation},ALLOW_REAL_GENERATION=${ALLOW_REAL_GENERATION:-false}"
for name in JOB_BUDGET_USD MAX_GEMINI_CALLS MAX_IMAGE_CALLS MAX_VEO_CLIPS MAX_TTS_CALLS PROMO_QA_THRESHOLD \
            PROMO_GEMINI_MAX_USD PROMO_IMAGE_USD PROMO_VEO_USD_PER_SECOND PROMO_TTS_USD_PER_CHAR \
            GEMINI_MODEL PROMO_GEMINI_LOCATION PROMO_IMAGE_MODEL VEO_MODEL PROMO_VEO_TIMEOUT_SECONDS \
            PROMO_CHIRP_VOICE PROMO_TIMED_VOICE VIDGEN_RATE_LIMIT; do
  if [[ -n "${!name:-}" ]]; then
    [[ "${!name}" != *,* ]] || { echo "${name} must not contain a comma" >&2; exit 2; }
    common+=",${name}=${!name}"
  fi
done

docker build --platform linux/amd64 -t "${IMAGE}" .
docker push "${IMAGE}"

gcloud run jobs deploy "${WORKER}" \
  --image "${IMAGE}" --project "${GOOGLE_CLOUD_PROJECT}" --region "${REGION}" \
  --service-account "${SA}" --set-env-vars "${common}" \
  --command python --args=-m,vidgen.promo.jobs \
  --cpu 4 --memory 8Gi --tasks 1 --parallelism 1 --max-retries 0 --task-timeout 2h

gcloud run deploy "${SERVICE}" \
  --image "${IMAGE}" --project "${GOOGLE_CLOUD_PROJECT}" --region "${REGION}" \
  --service-account "${SA}" --set-env-vars "${common}" \
  --set-secrets "VIDGEN_API_KEY=${VIDGEN_API_KEY_SECRET}:latest" \
  --concurrency 1 --no-allow-unauthenticated --invoker-iam-check \
  --memory 1Gi --cpu 1 --timeout 120 --max-instances 5

gcloud run services describe "${SERVICE}" --project "${GOOGLE_CLOUD_PROJECT}" \
  --region "${REGION}" --format 'value(status.url)'
