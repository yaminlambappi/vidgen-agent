# Architecture

## System overview

VidGen Agent V2 is a Python AI film production system organized around four
production pipelines sharing a common provider, budget, and quality infrastructure.

```
┌─────────────────────────────────────────────────────────────────┐
│                         Entry points                            │
│  cli.py → vidgen.cli → dispatch: promo | cinematic | ads | scifi│
│  main.py → FastAPI async API (promo pipeline)                   │
└──────────────────────┬──────────────────────────────────────────┘
                       │
       ┌───────────────┼───────────────────────────────┐
       │               │               │               │
  ┌────▼─────┐  ┌──────▼─────┐  ┌─────▼────┐  ┌──────▼────┐
  │  promo/  │  │ cinematic/ │  │   ads/   │  │  scifi/   │
  │  15–30s  │  │   30–60s   │  │  8–180s  │  │  30–60s   │
  │ (client  │  │ (3-gate    │  │ (text-   │  │ (legacy   │
  │  media)  │  │  approval) │  │ to-video)│  │  sci-fi)  │
  └────┬─────┘  └──────┬─────┘  └─────┬────┘  └──────┬────┘
       │               │               │               │
       └───────────────┼───────────────┘               │
                       │                               │
         ┌─────────────▼──────────────────┐           │
         │      Shared infrastructure     │           │
         │  providers/ — Veo, Storage     │           │
         │  promo/budget.py — Budget       │           │
         │  promo/cloud.py — Cloud (Gemini)│           │
         │  promo/qa.py — Quality checks   │           │
         │  utils/retry.py — Retry policy  │           │
         │  utils/media.py — FFmpeg        │           │
         └─────────────┬──────────────────┘           │
                       │                               │
         ┌─────────────▼──────────────────┐           │
         │   cinematic/intelligence/      │           │
         │   (AI creative roles layer)    │           │
         │   BrandAnalyst                 │           │
         │   CampaignStrategist           │           │
         │   CreativeDirector             │           │
         │   TreatmentWriter              │           │
         │   ImageCritic / VideoCritic    │           │
         │   CorrectionEngine             │           │
         │   ProductionBible              │           │
         └────────────────────────────────┘           │
                                                       │
         ┌────────────────────────────────┐           │
         │   scifi/ (independent legacy)  ◄───────────┘
         └────────────────────────────────┘
```

## Pipeline architecture

### Promo pipeline (`vidgen/promo/`)

**Purpose:** 15 or 30-second promotional video from client media (photos, clips, logo).

**Workflow:**
1. `prepare_assets()` — validate, hash, and normalize all client media
2. `offline_plan()` / `cloud.plan()` — storyboard with beat-synced shots
3. `plan_voice()` — TTS or local speech synthesis with word-level timing
4. `schedule()` — fit voice to shot grid, snap to music beats
5. Approval gate: animatic + contact sheet + voice options → user approval
6. `_populate_clips()` — Veo I2V or simulation clips, motion QA, fallback
7. `mix()` — music (build/drop), sidechain-ducked voice, licensed SFX
8. `render_animatic()` / `master()` — FFmpeg assembly
9. `evaluate_quality_bar()` — technical QA (LUFS, frozen frames, cuts, etc.)

**Key constraints:**
- No code-drawn illustrations ever enter the visual track
- Zero Veo calls before explicit `approved=True`
- Budget caps checked before every paid call
- Storyboard schema validates: hook < 1.5s, hold ≤ 3.0s, single text layer

### Cinematic pipeline (`vidgen/cinematic/`)

**Purpose:** 30–60s art-directed short film through three human approval gates.

**Gates:**
1. Concept gate → user picks one of 5 concepts (`--concept N`)
2. Keyframe gate → user picks one still per shot (`--keyframes 1=2,2=1`)
3. Take gate → user picks one motion take per shot (`--takes 1=1,2=3`)

**Intelligence layer integration (`vidgen/cinematic/intelligence/`):**
- `BrandAnalyst` → `CampaignStrategist` → `CreativeDirector` → `ProductionBible`
- `TreatmentWriter` generates unique narrative_purpose per shot
- `ImageCritic` / `VideoCritic` evaluate with 85/100 acceptance threshold
- `CorrectionEngine` produces targeted revision directives
- `VisualMemoryManager` tracks approved assets for cross-shot reference

### Ads pipeline (`vidgen/ads/`)

**Purpose:** 8–180s text-to-video commercial using Veo text-to-video segments.

**Workflow:**
1. `research()` — Gemini + Google Search grounding for company facts
2. `offline_story()` / `cloud._json()` → `AdStory` with per-segment Veo prompts
3. Approval gate: storyboard + cost estimate → user approval
4. `_render_takes()` — Veo segments with motion QA and visual review retry
5. `master()` — music bed, final render

**Key design:**
- Segments never fall back to static plates after generation failure
- Budget guard prevents spending beyond estimate

### Scifi pipeline (`vidgen/scifi/`)

**Purpose:** Legacy 30–60s sci-fi short from a premise. Independent of other pipelines.

**Entry:** `vidgen/cli.py generate()` (the top-level CLI module)

---

## Intelligence layer (`vidgen/cinematic/intelligence/`)

### Models (`models.py`)

```
BrandProfile          ← brief + research → locked brand intelligence
CampaignStrategy      ← brand → campaign theme, messaging hierarchy
CinematicConcept      ← strategy → one developed advertising concept
CinematicConceptSet   ← 3-10 ranked concepts for one brief
ProductionBible       ← versioned creative constitution
  ├── BrandProfile
  ├── CampaignStrategy
  ├── CinematicConcept (selected)
  ├── VisualIdentity
  ├── SubjectIdentity[] (verbatim identity text for all subjects)
  └── AssetRecord[] (keyframes, takes, references with hashes/provenance)
TreatmentPlan         ← bible + concept → shot-level treatment
  ├── SoundDesignPlan (written first)
  ├── VisualIdentity
  ├── SubjectIdentity[]
  └── ShotSpec[] (each with unique narrative_purpose)
ShotSpec              ← one shot: narrative, cinematography, continuity, generation params
EvaluationResult      ← multimodal critic output (overall_score, critical_defects)
CorrectionDirective   ← targeted defect diagnosis and prompt revision
EditDecisionList      ← structured timeline with EDL entries
```

### Roles (`roles.py`)

Each role is a class with `__call__`. Roles degrade gracefully to offline
fallbacks when no Gemini client / budget is available.

| Role | Input | Output |
|---|---|---|
| BrandAnalyst | brief dict | BrandProfile |
| CampaignStrategist | BrandProfile, duration | CampaignStrategy |
| CreativeDirector | BrandProfile, CampaignStrategy, duration | CinematicConceptSet |
| TreatmentWriter | ProductionBible, CinematicConcept, duration | TreatmentPlan |
| ArtDirector | BrandProfile, CinematicConcept | VisualIdentity |
| Cinematographer | ShotSpec, ProductionBible | enriched ShotSpec |
| ImageCritic | image Path, ShotSpec, ProductionBible | EvaluationResult |
| VideoCritic | video Path, frames, ShotSpec, ProductionBible | EvaluationResult |
| CorrectionEngine | EvaluationResult, ShotSpec, ProductionBible, attempt | CorrectionDirective |
| ContinuitySupervisor | [(ShotSpec, Path)], ProductionBible | [CorrectionDirective] |
| VisualMemoryManager | ProductionBible, AssetRecord | (mutates bible) |
| FilmEditor | TreatmentPlan, picks dict | EditDecisionList |
| SoundDirector | TreatmentPlan | audio direction dict |
| FinalQualitySupervisor | video, treatment, bible, checks | assessment dict |

### Knowledge base (`knowledge.py`)

Curated original summaries indexed by industry category and topic:
- technology, food_and_beverage, luxury, fashion, real_estate, corporate,
  fitness_and_health, restaurant, retail, automotive, generic

`detect_category(text)` → category string  
`knowledge_block(category, topics, max_entries)` → prompt-ready text

---

## Provider layer

### Veo (`providers/video.py`)

`VeoVideoGenerator.generate_shot()`:
- Validates duration against `VEO_VALID_DURATIONS` (4, 6, 8s)
- Supports: text-to-video, image-to-video, first+last frame, extend
- Reference images: ASSET and STYLE types (not SUBJECT)
- Polls with exponential backoff and timeout
- Returns `GenerationJob` with status and artifact_uri

### Storage (`providers/storage.py`)

`CloudStorageProvider`: GCS operations with optimistic locking for state
(write_state/read_state) used by the Cloud Run jobs backend.

---

## Security model

- API key: `VIDGEN_API_KEY`, compared with `hmac.compare_digest`
- Asset paths: `api_asset_reference()` restricts to configured bucket + prefix
- HTML output: `html.escape()` on all untrusted content (review board)
- Research grounding: website content treated as data, not instructions
- No hardcoded credentials anywhere in the codebase
- Budget guard: every paid call requires a successful `budget.reserve()` before submission

---

## Configuration

All settings are in `vidgen/config.py` via environment variables. Key settings:

| Variable | Default | Purpose |
|---|---|---|
| FILM_MODE | simulation | "production" to enable paid calls |
| ALLOW_REAL_GENERATION | false | Must also be "true" for paid calls |
| GOOGLE_CLOUD_PROJECT | (from ADC) | GCP project for all Vertex AI calls |
| GOOGLE_CLOUD_LOCATION | us-central1 | Vertex AI region |
| GEMINI_MODEL | gemini-2.5-flash | Vertex AI Gemini model |
| VEO_MODEL | veo-3.1-generate-001 | Vertex AI Veo model |
| PROMO_IMAGE_MODEL | imagen-3.0-generate-002 | Image generation model |
| JOB_BUDGET_USD | 15 | Per-job hard dollar ceiling (promo/ads) |
| CINEMATIC_JOB_BUDGET_USD | 300 | Per-job hard dollar ceiling (cinematic) |

Both `FILM_MODE=production` and `ALLOW_REAL_GENERATION=true` are required
to enable any paid provider call. Setting only one of them has no effect.
