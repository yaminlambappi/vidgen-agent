# Benchmarking Framework

## Overview

The VidGen Agent V2 benchmarking suite compares generation quality and cost
across the original and upgraded pipelines using five representative briefs.

**Benchmarking status:** Benchmarks require live GCP access and paid generation
to produce meaningful results. The framework is defined here and the
configuration files are ready; actual results are recorded when live runs are
authorized.

## Representative briefs

| ID | Category | Brief file | Pipeline |
|---|---|---|---|
| `tech_lamlab` | Technology | `examples/lamlab.json` | promo/cinematic |
| `food_coffee` | Restaurant | `examples/coffee_shop.json` | promo |
| `fitness` | Fitness/Health | `examples/fitness_studio.json` | promo |
| `saas` | SaaS | `examples/saas_product.json` | promo/cinematic |
| `luxury` | Luxury (placeholder) | (see below) | cinematic/ads |

## Evaluation dimensions

For each brief, evaluate:

1. **Creative originality** (human score, 1–10)
   - Are the concepts distinct from each other?
   - Are the narrative purposes per shot unique and meaningful?
   - Does the concept feel specific to this brand?

2. **Visual consistency** (human score, 1–10)
   - Do shots share a coherent visual identity?
   - Is the lighting consistent across cuts?
   - Are subject identities maintained?

3. **Narrative quality** (human score, 1–10)
   - Does the edit tell a clear story?
   - Is the emotional arc legible?
   - Is pacing appropriate?

4. **Product accuracy** (human score, 1–10)
   - Is the product correctly represented?
   - Are brand colors respected?
   - Is the offer communicated?

5. **Editing quality** (automated + human)
   - Cut count per 30s
   - Longest shot hold
   - Hook duration
   - Audio LRA

6. **Cost** (automated)
   - Estimated vs actual Veo cost
   - Total API calls
   - Budget utilization %

7. **Production reliability** (automated)
   - % of shots requiring correction
   - % that escalated to human
   - Total retry count

## Running benchmarks

### Simulation (no cost, no live generation)

```bash
# Promo pipeline — coffee shop
python -m vidgen.cli promo --brief examples/coffee_shop.json --out /tmp/bench/coffee --simulation

# Cinematic pipeline — LAMLAB
python -m vidgen.cli cinematic \
  --company "LAMLAB" \
  --story "AI-powered lab automation for research scientists" \
  --tone "Precise, confident, modern" \
  --duration 30 \
  --out /tmp/bench/lamlab \
  --simulation
```

### Live (requires explicit authorization and budget cap)

```bash
# Requires FILM_MODE=production, ALLOW_REAL_GENERATION=true
# Requires explicit --budget-usd to cap spending

python -m vidgen.cli promo \
  --brief examples/coffee_shop.json \
  --out /tmp/bench/coffee-live \
  --budget-usd 10

python -m vidgen.cli ad \
  --business "LAMLAB" \
  --prompt "30s technology advertisement for lab automation platform" \
  --duration 30 \
  --budget-usd 10 \
  --out /tmp/bench/lamlab-ad
```

## Comparison: V1 vs V2 (offline / simulation)

| Dimension | V1 (original) | V2 (upgraded) | Verified? |
|---|---|---|---|
| Concept diversity | Fixed device templates | 5 brief-aware concepts, all distinct | ✓ (test) |
| Shot narrative diversity | Same `clause` repeated per shot | Unique narrative_purpose per shot | ✓ (test) |
| Subject identity | Text strings only | SubjectIdentity locked, verbatim in every prompt | ✓ (test) |
| Keyframe ranking | Luminance contrast only | Multimodal (live), luminance fallback (sim) | ✓ (design) |
| Critical defect handling | None | Auto-reject + correction directive | ✓ (test) |
| Model identifiers | Invalid (gemini-3.5-flash) | Valid (gemini-2.5-flash, imagen-3.0-generate-002) | ✓ (test) |
| Production bible | None | Versioned, persisted in job state | ✓ (test) |
| Asset provenance | Cache keys only | sha256, model_id, params, approval status | ✓ (test) |

## Benchmark result storage

Results are stored in `docs/benchmark_results/` (not committed; excluded by .gitignore).

Each benchmark run produces:
- `meta.json` — brief ID, pipeline, mode, timestamp, model versions
- `quality_report.json` — automated measurements
- `human_scores.json` — human reviewer scores (filled in after review)
- `cost_report.json` — budget utilization
- `generation_log.json` — per-shot attempt history

## Human review protocol

1. Watch the generated film without reading the QA report.
2. Score each dimension from 1–10 independently.
3. Record specific observations (timestamps, defects, strengths).
4. Compare scores against the automated measurements.
5. Record disagreements with model-assigned scores for calibration.

## Limitations

- Benchmarks assess technical compliance and human preference at a point in time.
- Creative quality is subjective and may vary with reviewer taste.
- Model outputs change across versions; re-run benchmarks when models are updated.
- Simulation benchmarks cannot assess actual generation quality.
- Cost estimates are not billing receipts.

No cinematic quality improvements have been proven until actual generated
films have been evaluated by human reviewers. This document describes the
framework; results will be recorded when live runs are authorized.
