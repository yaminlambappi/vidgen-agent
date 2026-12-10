# Google Cloud Platform Setup

## Prerequisites

- A Google Cloud project with billing enabled
- gcloud CLI authenticated (`gcloud auth application-default login`)
- Python 3.11+ recommended (3.10 works but generates deprecation warnings from google-api-core)

## Enable required APIs

```bash
gcloud services enable \
  aiplatform.googleapis.com \
  texttospeech.googleapis.com \
  speech.googleapis.com \
  storage.googleapis.com \
  --project YOUR_PROJECT_ID
```

## IAM requirements

The service account (or user) running the agent needs these roles:

| Role | Purpose |
|---|---|
| `roles/aiplatform.user` | Vertex AI model calls (Gemini, Veo, Imagen) |
| `roles/storage.objectAdmin` | GCS bucket read/write for media assets |
| `roles/cloudtexttospeech.user` | Cloud TTS narration |
| `roles/cloudspeech.client` | Cloud Speech-to-Text for TTS alignment |

For Cloud Run deployment, see `scripts/iam_requirements.md`.

## GCS bucket

Create a bucket for media assets:

```bash
gsutil mb -p YOUR_PROJECT_ID -l us-central1 gs://YOUR_BUCKET_NAME
```

Set the bucket name in `GCS_BUCKET` environment variable.

## Environment variables

Copy `.env.production.template` to `.env` and fill in:

```bash
FILM_MODE=production
ALLOW_REAL_GENERATION=true
GOOGLE_CLOUD_PROJECT=your-project-id
GOOGLE_CLOUD_LOCATION=us-central1
GCS_BUCKET=your-bucket-name
GEMINI_MODEL=gemini-2.5-flash
VEO_MODEL=veo-3.1-generate-001
PROMO_IMAGE_MODEL=imagen-3.0-generate-002
JOB_BUDGET_USD=15
CINEMATIC_JOB_BUDGET_USD=300
```

**Never commit `.env` to version control.**

## Model availability

### Veo 3.1 (`veo-3.1-generate-001`)
- Available in `us-central1` via Vertex AI
- Requires Vertex AI access approval (apply at cloud.google.com/vertex-ai/generative-ai/docs/video/overview)
- Supported modes: text-to-video, image-to-video (first frame)
- Supported durations: 4, 6, 8 seconds
- Supported aspect ratios: 16:9, 9:16

### Gemini 2.5 Flash (`gemini-2.5-flash`)
- Available via `us-central1` or multi-region `us`
- Used for storyboard planning, visual QA, creative concepts, corrections

### Imagen 3 (`imagen-3.0-generate-002`)
- Available via `us-central1`
- Used for keyframe generation in cinematic mode

### Cloud Text-to-Speech (Chirp 3 HD)
- Uses `google.cloud.texttospeech` SDK (not a Gemini model)
- Voice names: `en-US-Chirp3-HD-Aoede`, `en-US-Chirp3-HD-Fenrir`, etc.
- Configure via `PROMO_VOICE_OPTIONS` env var

## Cost estimates

Estimates use configured rates in `vidgen/config.py`. They are **not billing receipts**.
Check actual charges in Cloud Billing.

| Service | Default rate setting | Typical use |
|---|---|---|
| Veo generation | `PROMO_VEO_USD_PER_SECOND=0.20` | 4s clip ≈ $0.80 |
| Gemini call | `PROMO_GEMINI_MAX_USD=0.15` | Per call |
| Imagen call | `PROMO_IMAGE_USD=0.10` | Per image |
| Cloud TTS | `PROMO_TTS_USD_PER_CHAR=0.00003` | Per character |

GCS storage and compute costs are billed separately and not tracked in the pipeline.

## Regional note

Veo 3.1 is available in `us-central1`. Set `GOOGLE_CLOUD_LOCATION=us-central1`.
Gemini Flash can use the multi-region endpoint (`PROMO_GEMINI_LOCATION=us-central1`
or `us`). Using different regions for different models is supported.

## Verification

Run the diagnostic before any paid job:

```bash
python -m vidgen.cli promo --help
python -m vidgen.cli cinematic --help
python -m vidgen.cli ad --help
```

Run the simulation smoke test (no GCP required):

```bash
python -m vidgen.cli promo --brief examples/coffee_shop.json --out /tmp/test-promo --simulation
```
