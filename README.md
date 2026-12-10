# VidGen Agent V2

Autonomous AI cinematic production system. Generates premium promotional films from a business brief — from brand analysis and concept development through storyboard, keyframe generation, video production, evaluation, editing, and final delivery.

## Pipelines

| Command | Duration | Input | Description |
|---|---|---|---|
| `promo` | 15–30s | Client media (photos, clips, logo) | Beat-synced promotional video |
| `cinematic` | 30–60s | Story and tone | Art-directed film with 3 approval gates |
| `ad` | 8–180s | Business name and brief | Text-to-video commercial (Veo segments) |

## Quick start

Install Python 3.11+, FFmpeg with libass, and eSpeak NG.

```bash
pip install -r requirements.txt
```

### Promo (simulation, no paid calls)

```bash
python -m vidgen.cli promo --brief examples/coffee_shop.json --out out/coffee
```

### LAMLAB technology brief

```bash
python -m vidgen.cli promo --brief examples/lamlab.json --out out/lamlab
```

### Cinematic (simulation)

```bash
python -m vidgen.cli cinematic \
  --company "LAMLAB" \
  --story "AI-powered lab automation for research scientists" \
  --tone "Precise, confident, modern" \
  --duration 30 \
  --out out/lamlab-cinematic \
  --simulation
```

### Text-to-video ad (simulation, approval gate)

```bash
python -m vidgen.cli ad \
  --business "LAMLAB" \
  --prompt "30-second technology advertisement for lab automation platform" \
  --duration 30 \
  --budget-usd 10 \
  --out out/lamlab-ad \
  --simulation
```

## Production mode

Set both environment variables to enable paid model calls:

```bash
export FILM_MODE=production
export ALLOW_REAL_GENERATION=true
export GOOGLE_CLOUD_PROJECT=your-project-id
```

Veo calls only run after explicit approval (`--approve` or `approved=True`).
Every paid call checks budget limits before submitting.

## Creative intelligence layer

V2 adds an AI creative intelligence layer at `vidgen/cinematic/intelligence/`:

- **BrandAnalyst** — extracts brand profile from brief without inventing facts
- **CampaignStrategist** — campaign theme and messaging hierarchy
- **CreativeDirector** — 5 distinct ranked concepts with emotional hooks
- **TreatmentWriter** — shot-level treatment with unique narrative purpose per shot
- **ImageCritic / VideoCritic** — multimodal evaluation with 85/100 acceptance threshold
- **CorrectionEngine** — targeted defect diagnosis; escalates at retry limit
- **ProductionBible** — versioned creative constitution with asset provenance

## Project brief format

See `examples/coffee_shop.json`, `examples/lamlab.json`, or `examples/saas_product.json`.

Required: `business_name`, `product_or_service`, `offer`, `target_audience`, `tone`, `cta_text`, `cta_url` or `cta_phone`, `brand_colors`, `logo`, at least one `image`.

Optional: `voiceover_lines`, `headlines`, `duration` (15 or 30), `aspect_ratios`, `language`.

## Tests

```bash
# Fast tests (no FFmpeg, no GCP)
python -m pytest tests/test_config.py tests/test_rate_limit.py \
  tests/test_config_env.py tests/test_intelligence.py -q

# Schema and unit tests
python -m pytest tests/test_promo.py::test_valid_storyboard_and_paid_editor_constraints
python -m pytest tests/test_cinematic.py::test_concept_gate_writes_a_board_and_makes_no_paid_call
python -m pytest tests/test_ads.py::test_approval_gate_stops_before_any_veo_call
```

## API

```bash
VIDGEN_API_KEY=secret uvicorn main:app

curl -X POST http://localhost:8000/generate \
  -H "Authorization: Bearer secret" \
  -H 'Content-Type: application/json' \
  --data-binary @api-brief.json
```

## Documentation

- `docs/AUDIT.md` — repository audit findings
- `docs/REQUIREMENTS_MATRIX.md` — requirement-by-requirement verification status
- `docs/ARCHITECTURE.md` — system design
- `docs/GCP_SETUP.md` — Google Cloud setup and model identifiers
- `docs/QUALITY_EVALUATION.md` — evaluation criteria and thresholds
- `docs/BENCHMARKING.md` — benchmarking framework
- `docs/LAMLAB_BENCHMARK.md` — live benchmark spec ($25 hard cap, not executed)
- `docs/IMPLEMENTATION_REPORT.md` — implementation progress, test evidence, known limitations

## Configuration

Key environment variables (see `vidgen/config.py` for all settings):

| Variable | Default | Purpose |
|---|---|---|
| `FILM_MODE` | `simulation` | Set to `production` for paid calls |
| `ALLOW_REAL_GENERATION` | `false` | Also set to `true` for paid calls |
| `GOOGLE_CLOUD_PROJECT` | (from ADC) | GCP project |
| `GOOGLE_CLOUD_LOCATION` | `us-central1` | Vertex AI region |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Gemini model |
| `VEO_MODEL` | `veo-3.1-generate-001` | Veo model |
| `PROMO_IMAGE_MODEL` | `imagen-3.0-generate-002` | Image generation model |
| `JOB_BUDGET_USD` | `15` | Per-job dollar ceiling (promo/ads) |
| `CINEMATIC_JOB_BUDGET_USD` | `300` | Per-job dollar ceiling (cinematic) |

Both `FILM_MODE=production` and `ALLOW_REAL_GENERATION=true` are required
for any paid call. Neither flag alone is sufficient.

## Known limitations

- Full test suite (`pytest`) times out in environments without a fast FFmpeg build.
  Run specific modules as shown above.
- Multimodal keyframe evaluation is wired into the cinematic pipeline in production
  mode. In simulation mode it returns neutral non-approving scores.
- Bengali TTS (bn-BD, bn-IN) has not been verified against current Chirp 3 HD availability.
- Benchmarking results require live GCP runs; no actual generated films have been
  evaluated yet. Structural quality improvements are confirmed by unit tests.

