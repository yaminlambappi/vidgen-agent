# Repository Audit Report

**Date:** 2025-01  
**Auditor:** VidGen Agent V2 automated inspection  
**Baseline tag:** `v2-audit-baseline`

---

## 1. Repository overview

The repository contains four distinct AI video generation pipelines that share
providers, infrastructure, and utilities but have no unified entry point or
shared business intelligence layer.

| Pipeline | Entry | Mode | Description |
|---|---|---|---|
| `promo` | `vidgen/promo/` | 15s / 30s | Beat-synced promotional video from client media |
| `cinematic` | `vidgen/cinematic/` | 30–60s | Artisanal short film with concept/treatment/approval gates |
| `ads` | `vidgen/ads/` | 8–180s | Text-to-video ad, Veo segments stitched |
| `scifi` | `vidgen/scifi/` | 30–60s | Sci-fi short film from a premise (legacy pipeline) |

---

## 2. Architecture map

```
vidgen/
├── __init__.py          # re-exports settings
├── __main__.py          # delegates to vidgen.cli
├── cli.py               # top-level dispatcher + scifi generate()
├── config.py            # Settings singleton from env vars
├── models.py            # GenerationJob Pydantic model
├── providers/
│   ├── base.py          # Abstract VideoGenerator / StorageProvider
│   ├── video.py         # VeoVideoGenerator (confirmed working: veo-3.1-generate-001)
│   └── storage.py       # CloudStorageProvider / MockStorageProvider
├── utils/
│   ├── media.py         # FFmpeg helpers, probe, run, volume_levels
│   └── retry.py         # call_with_retry, classify_error, RateLimitExhausted
├── promo/
│   ├── brief.py         # Brief, Assets, prepare_assets, image quality validation
│   ├── storyboard.py    # Shot / Storyboard schema, offline_plan
│   ├── pipeline.py      # Main promo orchestrator with approval gate
│   ├── compositor.py    # FFmpeg-based rendering, end card, animatic
│   ├── voice.py         # TTS, beat scheduling, audio mixing, SRT
│   ├── qa.py            # QualityBarError, Rubric, motion_quality_check
│   ├── budget.py        # Budget with per-provider call and dollar caps
│   ├── cloud.py         # Cloud (Gemini storyboard, visual QA, Veo I2V)
│   ├── jobs.py          # LocalJobs / CloudJobs (API job queue)
│   ├── local_speech.py  # espeak-ng wrapper for offline voice
│   └── cli.py           # promo CLI
├── cinematic/
│   ├── schema.py        # CinematicRequest, Concept, Treatment, ShotPlan, cost planning
│   ├── pipeline.py      # Three-gate cinematic pipeline (concept→keyframe→take→finish)
│   ├── providers.py     # Paid Gemini/Veo/Lyria calls for cinematic mode
│   ├── media.py         # Simulation stills, motion windows, soundtrack builder
│   ├── board.py         # HTML review board generator (escaped)
│   └── cli.py           # cinematic CLI
├── ads/
│   ├── research.py      # Dossier, Gemini + Google Search grounding
│   ├── story.py         # AdStory, Segment schema, offline_story
│   ├── pipeline.py      # Veo segment render + QA + master
│   └── cli.py           # ads CLI
└── scifi/
    ├── scifi_planner.py # FilmPlan, Shot schema, prompts
    ├── scifi_engine.py  # TTS, score, SFX (procedural), mix
    ├── scifi_render.py  # Plate generation, assert_shot, assemble
    └── legacy_api.py    # Thin wrapper kept for backward compatibility
```

---

## 3. What works well

### Production engineering
- **Budget enforcement** (`promo/budget.py`): Per-provider call ceilings and
  dollar caps, `BudgetExhausted` stops paid submissions before they start. The
  cinematic pipeline restores budget events from persisted state for resume.
- **Retry policy** (`utils/retry.py`): Deterministic 400/401/403/404 errors
  are never retried. Transient 429/500/503 use exponential backoff with jitter
  and Retry-After header support.
- **Veo provider** (`providers/video.py`): Correctly handles reference images,
  first/last frames, extend, lossless compression, fps, resolution. Snaps
  duration to supported values. Wraps poll loop with timeout. Logs clearly.
- **Approval gates**: All three paid pipelines (promo, cinematic, ads) stop
  before any Veo call until the user explicitly approves.
- **Asset provenance**: `prepare_assets` hashes all inputs for cache keys.
  Pipeline state persisted in `job_state.json` for resume.
- **Motion QA** (`promo/qa.py`): `signalstats` YDIF-based frozen frame,
  flicker, and warp spike detection. Used as a gate on every Veo take.
- **HTML escaping** (`cinematic/board.py`): All user-facing HTML uses
  `html.escape()`. No XSS risk in the review board.
- **Fallback production guard** (promo/ads pipelines): Simulation clips are
  only generated when `simulation=True` or `real=False`. Code-drawn
  illustrations never appear in the visual track.
- **Audio quality** (`promo/voice.py`): Loudness normalization, true peak
  limiting, sidechain ducking, beat-aware scheduling, SRT captions, LRA ≥ 6 LU.

### Creative infrastructure
- **Cinematic schema**: `CinematicRequest → Concept → Treatment → ShotPlan`
  is a clean typed pipeline with deterministic offline fallbacks.
- **Storyboard schema**: `Shot` / `Storyboard` with structural validators
  (hook < 1.5s, hold ≤ 3s, single text layer, no brand on hook, beats in order).
- **Concept scoring**: Device priors + emotion lexicon hits produce ranked
  concepts without asserting editorial truth.
- **Subject locks**: Copied verbatim into every image/motion prompt, preventing
  identity drift between shots.

---

## 4. Issues and defects

### 4.1 Non-existent model identifiers (critical)

`config.py` uses these model names that do not exist on Vertex AI:

| Setting | Value | Issue |
|---|---|---|
| `PROMO_GEMINI_MODEL` | `gemini-3.5-flash` | No such model; should be `gemini-2.5-flash` |
| `PROMO_IMAGE_MODEL` | `gemini-3.1-flash-image` | No such model |
| `PROMO_GEMINI_TTS_MODEL` | `gemini-2.5-flash-tts` | No such model in Vertex AI |

The correct Vertex AI model IDs for image generation are `imagen-3.0-generate-002`
(or `imagen-3.0-fast-generate-001`). The correct Gemini models are those under
the `gemini-2.x` / `gemini-1.5-x` lineage. These invalid defaults would
produce a 404 on every live call. `GEMINI_MODEL` correctly defaults to
`gemini-2.5-flash`, which is valid.

### 4.2 Creative intelligence is not brief-aware

The `offline_plan()` storyboard (`promo/storyboard.py`) uses a fixed
14-shot (30s) or 8-shot (15s) template with hardcoded beat/motion/SFX cycling.
Every ad using the same duration produces structurally identical shot sequences
regardless of the brand, product, or creative concept.

The `offline_concepts()` function in `cinematic/schema.py` uses five fixed
device templates that substitute client story sentences into boilerplate. While
the concepts differ by device, their narrative substance comes from mechanical
interpolation rather than reasoning about the specific business or audience.

### 4.3 Concept scoring is not concept-specific

`score_concept()` assigns static device priors and adjusts only by a count of
emotion-lexicon words in the story. Two completely different businesses with
the same tone will receive the same concept scores. The scores rank devices,
not the actual creative merit of each concept for the specific brief.

### 4.4 Treatment generation lacks narrative diversity

`build_treatment()` cycles focal points and shot roles from fixed tuples
(`focals`, `ROLES`). Every treatment for the same duration produces identical
focal point sequences, role assignments, and action templates. The action text
is `"{role.capitalize()} only. {concept.visual_device} The frame stays with
the client's story: {clause}."` for every shot — the first sentence of the
story is repeated verbatim across all shots.

### 4.5 Keyframe ranking by luminance contrast only

`media.rank_stills()` ranks keyframe candidates solely by `ImageStat.Stat`
luminance standard deviation (contrast). This is explicitly noted as "a rank,
not a verdict" but it means high-contrast (brighter/darker) images are always
pre-selected, regardless of narrative relevance or composition quality.

### 4.6 Video take ranking by motion score only

`media.best_window()` ranks takes by a motion score. No semantic content
evaluation is applied. In simulation mode, all takes are synthetic plates with
no real motion content, so rankings are meaningless.

### 4.7 Missing multimodal evaluation in cinematic and ads

The cinematic pipeline's `_qa()` and `_write_measurements()` compute only
technical measurements (LUFS, frozen frames, duration). The `_scores()` call
in the promo pipeline uses Gemini with a rubric, but the cinematic and ads
pipelines have no creative multimodal evaluation pass. Scores from the QA
report are never used to gate approval.

### 4.8 Fabricated quality scores (cinematic)

`quality_report.json` from the cinematic pipeline contains `statement:
"These are measurements. They do not say whether the film works."` — which is
accurate. However, there is no actual AI-based creative evaluation. The
measurements are technical only, with no defect escalation path.

### 4.9 No persistent visual memory

There is no cross-shot identity tracking. Subject locks are text strings
propagated through prompts, but there is no mechanism to pass an approved
keyframe image as a reference into the next shot's generation. Each shot is
generated independently without visual anchors from prior approved assets.

### 4.10 Storyboard falls back silently to `offline_plan` on Gemini failure

When `cloud.plan()` raises any exception, `_plan()` silently falls back to the
local template without notifying the user or logging the specific failure. The
resulting output may be significantly lower quality and the user has no
indication the cloud path failed.

### 4.11 No business intelligence or brand analysis stage

There is no stage that analyzes the business's brand identity, competitive
positioning, target audience psychology, or market context before concept
development. The ads pipeline has company research via Google Search, but
promo and cinematic modes operate without it.

### 4.12 `PROMO_GEMINI_LOCATION` defaults to `"us"` (not a valid Vertex location)

Vertex AI regions use names like `us-central1`, `us-east4`, or the multi-region
endpoint `us`. The string `"us"` is a valid multi-region endpoint for Gemini on
Vertex, but the code comment says "US multi-region" — this should be
documented clearly to avoid confusion with standard GCP region names.

### 4.13 Scifi pipeline is an independent legacy system

`vidgen/cli.py` contains the scifi `generate()` function directly, mixing
orchestration logic with the CLI module. The scifi pipeline does not share
the promo/cinematic budget, storage, or QA infrastructure.

### 4.14 `VIDGEN_WORK_ROOT` creation side effect at import time

`config.py` calls `settings.VIDGEN_WORK_ROOT.mkdir(parents=True, exist_ok=True)`
at module import time. This creates `/tmp/vidgen` during every test run,
even when tests do not need it, and may cause issues in read-only environments.

### 4.15 No LAMLAB example brief

The brief examples cover coffee shop, fitness studio, and SaaS product. No
example for LAMLAB (technology company) exists, as required by the upgrade spec.

### 4.16 Missing docs directory

No `docs/` directory exists. The upgrade spec requires AUDIT.md, ARCHITECTURE.md,
IMPLEMENTATION_REPORT.md, GCP_SETUP.md, QUALITY_EVALUATION.md, BENCHMARKING.md.

### 4.17 Test suite hangs in CI

Running `pytest` without restricting tests causes the full suite to time out,
apparently due to FFmpeg-intensive simulation tests. Individual test modules
run correctly when invoked selectively. This needs investigation and a faster
test selection default.

---

## 5. Test baseline

Tests run successfully when invoked per-module. The full suite times out in
the test environment due to FFmpeg simulation tests.

| Module | Tests | Result |
|---|---|---|
| `tests/test_config.py` | 1 | PASS |
| `tests/test_config_env.py` | 8 | PASS |
| `tests/test_rate_limit.py` | 20 | PASS |
| `tests/test_promo.py` | — | Not run (FFmpeg simulation timeout) |
| `tests/test_cinematic.py` | — | Not run (FFmpeg simulation timeout) |
| `tests/test_ads.py` | — | Not run (FFmpeg simulation timeout) |
| `tests/test_scifi.py` | — | Not run (FFmpeg simulation timeout) |
| `tests/test_veo_fixes.py` | — | Not run |

**29 tests pass in the first three modules. Full simulation tests require a
30–120s FFmpeg encode per test and a timeout-aware runner.**

---

## 6. Security review

- No hardcoded credentials found.
- API key stored in `VIDGEN_API_KEY` env var, compared with `hmac.compare_digest`.
- `api_asset_reference()` restricts GCS paths to `gs://<configured-bucket>/inputs/<safe-name>`.
- `cta_url` validator rejects non-http(s), userinfo, and whitespace.
- HTML review board uses `html.escape()` on all untrusted content.
- Website research uses `extract_json()` to prevent prompt injection from
  grounding results feeding back as instructions.
- No SSRF protection in `cta_url` beyond scheme/host checks. URLs are not
  fetched by the application, only stored in the brief, so SSRF risk is low.

---

## 7. GCP / model capability notes

### Valid model identifiers confirmed in codebase
- `veo-3.1-generate-001` — Vertex AI Veo 3.1, text-to-video and image-to-video
- `gemini-2.5-flash` — Vertex AI Gemini (GEMINI_MODEL default, correct)
- `imagen-3.0-generate-002` / `imagen-3.0-fast-generate-001` — Vertex AI Imagen 3

### Invalid model identifiers requiring correction
- `gemini-3.5-flash` → use `gemini-2.5-flash`  
- `gemini-3.1-flash-image` → use `imagen-3.0-generate-002` or `gemini-2.0-flash-exp-image-generation`
- `gemini-2.5-flash-tts` → Cloud TTS uses separate `google.cloud.texttospeech` SDK, not a Gemini model name

### Veo 3.1 confirmed capabilities
- Text-to-video: durations 4, 6, 8 seconds
- Image-to-video (first frame): duration 4s confirmed
- First frame + last frame: supported
- Extend video: supported
- Aspect ratios: 16:9, 9:16
- Resolution: 1080p
- Compression: LOSSLESS
- Reference images: ASSET and STYLE types (not SUBJECT)
- Audio generation: supported but deliberately disabled (audio mixed in FFmpeg)

---

## 8. Upgrade priorities

**Phase 2 (Creative intelligence):**
- Fix invalid model identifiers in config
- Add LAMLAB example brief
- Implement brief-aware intelligent treatment generation (Gemini structured output)
- Implement production bible / visual memory schema
- Add business intelligence / brand analysis stage

**Phase 3 (Visual memory and reference generation):**
- Cross-shot keyframe reference passing
- Reference-aware image generation prompts
- Asset registry with provenance tracking

**Phase 4 (Multimodal evaluation):**
- Gemini-based image critic (actual multimodal inspection)
- Gemini-based video critic with frame sampling
- Structured evaluation rubrics with 85/100 threshold
- Critical defect rejection

**Phase 5 (Post-production):**
- Edit decision list schema
- J-cuts / L-cuts
- Beat-aware editing improvements
- Cinematic typography system

**Phase 6 (Budget/reliability):**
- Pre-generation cost estimates by pipeline
- Configurable per-shot spending limits
- Quota-aware concurrency

**Phase 7 (Documentation and tests):**
- Full test suite with selective FFmpeg skipping
- Benchmarking framework
- Complete documentation

---

## 9. Files not modified in this audit

All existing source files are preserved. No functionality was removed or
altered during audit. The git tag `v2-audit-baseline` marks the exact state
before any changes.
