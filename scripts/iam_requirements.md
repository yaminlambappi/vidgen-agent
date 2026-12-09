# Cloud Run IAM

Use one private Cloud Storage bucket for input objects, cache, job state, and
deliverables. Grant the runtime service account object access on **that bucket**.

```bash
PROJECT="${GOOGLE_CLOUD_PROJECT}"
REGION="${GOOGLE_CLOUD_LOCATION:-us-central1}"
SA="${SERVICE_ACCOUNT_EMAIL:-vidgen-runner@${PROJECT}.iam.gserviceaccount.com}"
WORKER="${PROMO_WORKER_JOB:-vidgen-promo-worker}"
SERVICE="${CLOUD_RUN_SERVICE:-vidgen-api}"

gcloud services enable run.googleapis.com aiplatform.googleapis.com storage.googleapis.com \
  texttospeech.googleapis.com speech.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com \
  --project "${PROJECT}"
gcloud storage buckets add-iam-policy-binding "gs://${GCS_BUCKET}" \
  --member "serviceAccount:${SA}" --role roles/storage.objectAdmin
gcloud projects add-iam-policy-binding "${PROJECT}" \
  --member "serviceAccount:${SA}" --role roles/aiplatform.user
gcloud secrets add-iam-policy-binding "${VIDGEN_API_KEY_SECRET}" --project "${PROJECT}" \
  --member "serviceAccount:${SA}" --role roles/secretmanager.secretAccessor
```

The runtime account uses Application Default Credentials for Cloud TTS and
Speech-to-Text. Grant `roles/speech.client` on the speech project for Chirp
word alignment and `roles/run.viewer` if clients should see early worker
termination through Cloud Run operation status.
Enable billing and give the runtime account `roles/serviceusage.serviceUsageConsumer`
on the Cloud TTS quota project if requests use an explicit quota project.

Provision the service account, private bucket with uniform bucket-level
access, Artifact Registry Docker repository, and Secret Manager secret before
deploying. Keep the bucket private and use a lifecycle policy suited to your
retention requirements on `promo/cache/` and `promo/jobs/`. The deployer needs
Cloud Run deployment permissions, permission to act as the runtime account,
and Artifact Registry write access on the repository.

After creating the deployment, grant job execution with overrides on the worker
and service invocation to authorized callers.

```bash
gcloud run jobs add-iam-policy-binding "${WORKER}" --region "${REGION}" --project "${PROJECT}" \
  --member "serviceAccount:${SA}" --role roles/run.jobsExecutorWithOverrides
gcloud run services add-iam-policy-binding "${SERVICE}" --region "${REGION}" --project "${PROJECT}" \
  --member "${VIDGEN_CALLER_MEMBER}" --role roles/run.invoker
```

The deploy script sets Cloud Run concurrency to one and configures the worker
with zero automatic retries. The worker claims a job with a GCS generation
precondition, so a duplicate execution cannot charge the same job twice.
Provide Cloud Run's identity token in `X-Serverless-Authorization` and the app's
bearer token in `Authorization`. Give clients object viewer access or deliver
their files through your own private distribution channel.

See [.env.production.template](../.env.production.template) for supported settings.
For GCS asset inputs, upload to `gs://<bucket>/inputs/`. Keep the runtime bucket scoped
to this service. Callers who share this API token share the same trust boundary.
