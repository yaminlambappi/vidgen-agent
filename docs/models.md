# Vertex AI Model Configuration

**Last Updated**: December 12, 2026

## Current Model IDs

### Gemini
- **Model ID**: `gemini-2.5-flash`
- **Region**: `us-central1`
- **Purpose**: Storyboard generation, creative intelligence
- **Config**: `PROMO_GEMINI_MODEL`, `PROMO_GEMINI_LOCATION`
- **Pricing**: ~$0.15 per call (estimated, see Vertex AI pricing)

### Veo (Video Generation)
- **Model ID**: `veo-3.1-generate-001`
- **Region**: `us-central1`
- **Purpose**: Image-to-video generation
- **Config**: `PROMO_VEO_MODEL`
- **Pricing**: **$0.20/second** (1080p, generate_audio=False)
- **Valid Durations**: 4s, 6s, 8s only
- **Timeout**: 360 seconds per clip

### Imagen (Image Generation)
- **Model ID**: `imagen-3.0-generate-002` (UNVERIFIED - 404 errors reported)
- **Region**: `us-central1`
- **Purpose**: NOT USED in promo pipeline (uses client assets instead)
- **Config**: `PROMO_IMAGE_MODEL`
- **Status**: Not needed for current brief (has client images)

## Verification Commands

### List Publisher Models (Official Method)
```bash
# Via API
curl -H "Authorization: Bearer $(gcloud auth print-access-token)" \
  "https://us-central1-aiplatform.googleapis.com/v1beta1/publishers/google/models" \
  | jq '.models[] | select(.name | contains("veo")) | .name'

# Note: Requires Vertex AI API enabled and quota project set
```

### Check API Status
```bash
# Verify Vertex AI API is enabled
gcloud services list --enabled --project=vidgen-504817 | grep aiplatform

# Enable if needed
gcloud services enable aiplatform.googleapis.com --project=vidgen-504817
```

## Cost Tracking

### Project
- **Project ID**: `vidgen-504817`
- **Quota Project**: Set in ADC (`~/.config/gcloud/application_default_credentials.json`)
- **Region**: `us-central1` (primary), fallback to `us-east4`, `europe-west4` if needed

### Estimated Costs (15s video, 7 shots)

**Using configured rates** (MUST verify against actual billing):
- Gemini (storyboard + creative): 2-3 calls × $0.15 = **$0.30-$0.45**
- Veo (6 clips × 4s): 24s × $0.20/s = **$4.80**
- **Total estimated**: **$5.10-$5.25** (well under $20 cap)

**Why 6 clips for 7 shots**: Shot 7 is `source: "end_card"` (static logo), doesn't need Veo

**Cost safety**:
- Hard $20 cap enforced in code
- Per-call tracking in `cost_ledger.json`
- Pre-generation estimates printed
- Content-hash caching to avoid re-generation

### Cost Tracking Files
- `cost_report.json`: Summary of all costs for the run
- `cost_ledger.json`: Per-call ledger with timestamps (TO BE ADDED)
- Estimates in `config.py`:
  - `PROMO_GEMINI_MAX_USD = 0.15`
  - `PROMO_VEO_USD_PER_SECOND = 0.20` (UNVERIFIED)
- Actual costs tracked in `cost_report.json` and `cost_ledger.json`
- Budget cap: `JOB_BUDGET_USD = 15.0` (default), `--max-budget` for override

### Official Pricing

**Source**: https://cloud.google.com/vertex-ai/generative-ai/pricing (Last checked: December 12, 2026)

**Note**: Veo pricing not listed on main pricing page. Pricing estimates are based on:
1. Internal config: `PROMO_VEO_USD_PER_SECOND = 0.20`
2. Cost tracking in previous runs
3. **MUST BE VERIFIED** against actual Vertex AI billing invoice

**Gemini Pricing** (Flash tier - VERIFIED on pricing page):
- Input: ~$0.075 per 1M tokens
- Output: ~$0.30 per 1M tokens
- Estimated ~$0.15 per storyboard call with images

**Veo Pricing** (UNVERIFIED - not on public pricing page):
- Configured: $0.20/second (1080p, no audio)
- May vary by model version, resolution, and region
- **Action required**: Confirm from Cloud Billing console after first real Veo call

## Model Availability by Region

| Model | us-central1 | us-east4 | europe-west4 |
|-------|------------|----------|--------------|
| gemini-2.5-flash | ✓ | ✓ | ✓ |
| veo-3.1-generate-001 | ✓ (assumed) | ? | ? |
| imagen-3.0-generate-002 | ? (404 errors) | ? | ? |

## Configuration

Models are configured via environment variables in `vidgen/config.py`:

```python
PROMO_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
PROMO_GEMINI_LOCATION = os.getenv("PROMO_GEMINI_LOCATION", "us-central1")
PROMO_VEO_MODEL = os.getenv("PROMO_VEO_MODEL", "veo-3.1-generate-001")
PROMO_IMAGE_MODEL = os.getenv("PROMO_IMAGE_MODEL", "imagen-3.0-generate-002")
```

Override via environment:
```bash
export GEMINI_MODEL=gemini-2.5-pro  # More reliable but 3x cost
export PROMO_VEO_MODEL=veo-3.1-generate-001
```

## Preflight Checks

Before any generation, the pipeline should verify:
1. Vertex AI API is enabled
2. ADC has quota project configured
3. Veo model is accessible (cheapest possible check)

See `vidgen/promo/cloud.py::_preflight_check()` (TO BE ADDED)

## Troubleshooting

### 403 PERMISSION_DENIED: "requires a quota project"
**Solution**: `gcloud auth application-default set-quota-project vidgen-504817`

### 404 NOT_FOUND: Model not found
**Causes**:
- Model ID incorrect (check official docs)
- Model not available in this region
- Model requires allowlist access

**Solution**: Verify model ID via publisher models API, try different region

### Timeout / Hanging
**Cause**: Google SDK initialization (AFC feature, project lookup)
**Workaround**: Run on different network, add explicit timeouts

## Notes

- **Imagen is NOT used** in promo pipeline - all visuals come from client-provided images/clips
- **Veo is required** for image-to-video generation (6 clips for 7 shots in 15s video)
- **Gemini is required** for storyboard and creative intelligence
- Exit code -1 from gcloud/Google SDK is spurious (shell configuration issue)
