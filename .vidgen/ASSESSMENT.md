# VidGen AGENTS.md Compliance Assessment

> **STALE (2026-12-20):** This document predates the Phase 1 spine repair. Promo imports are fixed; orchestrator/Bible/critic/ledger/profiles exist. See `.vidgen/STATE.md` for the current evidence-based matrix. Do not treat the findings below as current blockers.

**Date**: 2024
**Status**: MAJOR ARCHITECTURAL GAP — Implementation does not match constitutional requirements

## Executive Summary

The current vidgen/ codebase contains fragments of an older "promo" and "cinematic" architecture that do not implement the AGENTS.md specification. The cleanup removed obsolete applications (promo, ads, scifi) but left cinematic/ with broken imports and no path to the required filmmaking intelligence system.

**Critical finding**: The existing cinematic pipeline is a monolithic shot generator, NOT the autonomous film production studio specified in AGENTS.md. Missing: orchestrator, filmmaking departments, Production Bible, self-correcting critic loop, Experience Ledger, genre profiles, and the core intelligence that makes clips into films.

## AGENTS.md Requirements vs. Current Implementation

### ✅ Present and Working
- Model Registry (`vidgen/model_registry.py`) with dynamic capability discovery
- Budget module (`vidgen/cinematic/budget.py`) with reservation logic
- Vertex AI integrations (`vidgen/providers/`) for Gemini, Veo, Imagen
- Schema definitions (`vidgen/cinematic/schema.py`) with Pydantic validation
- Configuration system (`vidgen/config.py`) with environment variables
- Some intelligence roles (`vidgen/cinematic/intelligence/roles.py`)
- Basic CLI entry point

### ❌ Missing or Broken

#### 1. Core Architecture (§3)
**Required**: Production Orchestrator (state machine + planner + budget governor) with filmmaking departments as modules with clear contracts
**Current**: Monolithic `cinematic/pipeline.py` (1600+ lines) that generates shots sequentially without departmental separation
**Gap**: No orchestrator, no typed decision contracts (`plan(context) → decision`, `review(asset, context) → critique`), departments mixed into pipeline logic

#### 2. Production Pipeline with Gates (§4)
**Required**: 13-stage pipeline with explicit gates: Intake → Strategy → Concept → Script → Bible → Shot Design → Sound Architecture → Generation → Inspection Loop → Edit → Mix → Final Review → Post-mortem
**Current**: Partial flow: concepts → treatment → keyframes → takes → edit, with approval prompts but no critic-driven gates
**Gap**: No Executive Producer strategy selection, no Production Bible stage, no Sound Architecture, no Critic inspection loop with corrective ladder, no post-mortem Experience Ledger entry

#### 3. Self-Correcting Production Loop (§6)
**Required**: `Generate → Inspect → Critique → Correct → Edit → Re-evaluate` with multimodal Critic receiving actual frames/audio and returning structured defects with corrective directives. Correction ladder: re-roll seed → rewrite prompt → change reference → redesign shot → change technique → redesign scene.
**Current**: Takes are generated and selected by contrast/quality scores, not inspected frame-by-frame by a Critic
**Gap**: No multimodal frame-level inspection, no defect taxonomy, no corrective ladder, no escalation policy, no retry bounds

#### 4. Production Bible (§9.2)
**Required**: Persistent versioned structured document per production containing characters (face references, wardrobe, voice), locations (layout, palette, lighting), props/products, visual style (color script, lens language), audio identity, narrative state. Bible compiled into shot prompts, changes versioned and invalidate dependent shots.
**Current**: None exists
**Gap**: No continuity data structure, no character/location/prop persistence, no reference image management, no versioned Bible, no shot-Bible linking

#### 5. Filmmaking Knowledge RAG (§9.3)
**Required**: Curated corpus of cinematography, screenwriting, editing, sound design, visual storytelling, color theory, advertising psychology, documentary ethics, animation principles, music-video grammar, genre conventions. Retrieved on decision with source/license tracking.
**Current**: `intelligence/knowledge.py` exists but appears unused
**Gap**: No knowledge corpus, no retrieval on creative decisions, no license tracking, no evaluation vs. no-retrieval baseline

#### 6. Experience Ledger (§9.4)
**Required**: Structured learning records per production: strategy → outcome, prompt patterns → scores, failure modes → corrections, editing decisions → final scores, Critic calibration. Query before planning similar shots, recency/sample-size weighting.
**Current**: None exists
**Gap**: No learning persistence, no strategy retrieval, no improvement over time

#### 7. Genre Profiles (§10)
**Required**: Executive Producer picks profile defining structure, pacing, shot vocabulary, sound approach, critic thresholds, budget allocation. Minimum: cinematic short, feature narrative, sci-fi, historical drama, human drama, luxury commercial, product spot, social vertical, documentary, explainer, animation, music video, trailer, corporate, experimental.
**Current**: None exists
**Gap**: No genre profiles, no profile selection, no profile-driven planning

#### 8. Any-Duration Strategy (§11)
**Required**: Hierarchical planning (film → acts → sequences → scenes → shots), windowed context, scene parallelism, checkpointing, drift control, long-form assembly with Critic review at each level
**Current**: Shot-level only, no hierarchical structure
**Gap**: No act/sequence/scene abstractions, no drift audits, no multi-level review

#### 9. Audio as First-Class (§12)
**Required**: Voice casting with distinct voices per character, delivery direction (emotion, pace, emphasis), Critic evaluation, lip-sync strategies, composed music (motifs, build/release), layered SFX/ambience, ducking, loudness normalization, stems
**Current**: Partial - `media.py` imports deleted voice modules, no voice casting, no music composition, no mix architecture
**Gap**: Missing voice/audio/music generation, no lip-sync, no sound direction, no Critic audio review, broken imports from deleted promo.voice

#### 10. Editing Standards (§13)
**Required**: Cut for emotion/rhythm first, match eyelines/screen direction/lighting/color, vary shot scale/duration, re-edit around unfixable shots, deliver master + platform variants + subtitles + production report
**Current**: Basic FFmpeg assembly exists in media.py
**Gap**: No rhythm analysis, no eyeline matching, no color grading, no subtitle generation, no platform variants, incomplete production report

#### 11. Resume and Idempotency (§15, §21)
**Required**: Transactional state machine, operation intent + fingerprint + remote ID persistence, reconcile ambiguous paid operations, never blindly resubmit, quarantine unknown-state operations
**Current**: Basic checkpoint/resume in pipeline.py
**Gap**: No operation fingerprinting, no remote ID reconciliation, no quarantine, no crash recovery tests

#### 12. Quality Rubric and Critic Calibration (§5, §6.3)
**Required**: 0-10 scores with written evidence per dimension: creative originality, narrative coherence, emotional impact, cinematography, production design, character consistency, performance, visual realism, motion quality, dialogue/voice, sound design, editing/pacing, engagement, commercial fit. Deterministic checks (resolution, duration, frozen frames, audio clipping, loudness, face similarity). Calibration set tracking, two-pass for high-stakes shots.
**Current**: Partial quality scoring exists but no multimodal frame-by-frame Critic
**Gap**: No rubric-driven Critic, no calibration tracking, no deterministic checks, no evidence timecodes

#### 13. Capability Probing (§7.2)
**Required**: Startup checks non-spending by default, verify SDK contracts/region/project access, distinguish documented/configured/probed/live-verified, cached results with expiry, record source/date/uncertainty
**Current**: Model registry has some capability metadata
**Gap**: No automated probing, no verification date tracking, no uncertainty flags, no cached probe results

#### 14. Safety and Provenance (§14)
**Required**: Content filter handling, no deceptive impersonation, no fabricated news/evidence, trademarks/IP respect, preserve SynthID watermarks, documentary reconstruction labeling, secure credential handling
**Current**: Basic credential handling exists
**Gap**: No content filter rejection handling, no watermark preservation, no IP gate, no documentary mode labeling

## Broken Dependencies

`vidgen/cinematic/media.py` and `vidgen/cinematic/pipeline.py` import from deleted `vidgen/promo/` modules:
- `vidgen.promo.compositor` (ENCODE constant, rendering functions)
- `vidgen.promo.qa` (_signalstats_series, measure_frozen_frames, motion quality)
- `vidgen.promo.voice` (AUDIO, choose_music, load_sfx_library, loudness, local_line, _voice_catalog)
- `vidgen.promo.cloud` (Cloud class for Gemini/Veo/Imagen calls with budget integration)

**Impact**: Cinematic pipeline cannot run. Import errors will occur on execution.

## Test Status

Tests reference both promo and cinematic:
- `tests/test_cinematic.py` - May be broken due to missing promo imports
- `tests/test_autonomy.py` - Exists
- `tests/test_intelligence.py` - Exists
- `tests/test_model_registry.py` - Should work

**Action required**: Run tests to establish actual baseline.

## Recommended Implementation Strategy

Per AGENTS.md §17 Phase 1 acceptance criteria: "30-60s ad produced autonomously, resumable, within budget, with a production report."

### Immediate Actions (Vertical Slice 1: Spine)

1. **Fix broken imports** (blocker)
   - Extract ENCODE, _signalstats_series, measure_frozen_frames from git history → `vidgen/utils/media.py`
   - Extract audio constants and loudness from git history → new `vidgen/utils/audio.py`
   - Extract Cloud class from git history → `vidgen/providers/gemini.py` (refactor to use existing provider pattern)
   - Remove broken voice/music imports for now (audio comes later)
   - Update cinematic imports

2. **Establish baseline** (evidence)
   - Run existing tests, record pass/fail/skip counts
   - Attempt simplest cinematic generation in simulation mode
   - Document what works vs. what's broken

3. **Implement minimal Orchestrator** (architecture)
   - Create `vidgen/orchestrator/state_machine.py` with explicit production states and transitions
   - Create `vidgen/orchestrator/planner.py` to select stages and departments
   - Move budget governor into orchestrator
   - Refactor cinematic/pipeline.py to call orchestrator, not replace it

4. **Implement Production Bible** (continuity foundation)
   - Create `vidgen/memory/bible.py` with Character, Location, Prop, VisualStyle schemas
   - Create versioning and invalidation logic
   - Modify shot prompt generation to compile from Bible
   - Add Bible initialization stage after Script

5. **Implement Film Critic** (quality loop)
   - Create `vidgen/departments/critic.py` with multimodal frame sampling
   - Implement structured defect taxonomy and scoring
   - Add deterministic checks (frozen frames, audio clipping)
   - Integrate into post-generation gate with accept/repair/regenerate verdicts

6. **Implement Correction Ladder** (self-correction)
   - Extend orchestrator to track attempt history per shot
   - Implement escalation: re-roll → rewrite → change reference → redesign
   - Add attempt bounds and cost tracking per correction rung

7. **End-to-End Validation** (acceptance)
   - Offline simulation: 30s commercial brief → Bible → shots → Critic loop → edit → report
   - Verify resume after crash at each stage
   - Verify budget governor blocks overruns
   - Run with mock generator injecting defects to test correction ladder
   - Document: test commands, results, evidence paths, known limitations

### Subsequent Phases (After Spine Works)

**Phase 2**: Executive Producer strategy selection, genre profiles, shot value-based budget allocation, Critic calibration tracking

**Phase 3**: Screenwriter depth, Sound Director with voice/music generation, Film Editor with rhythm analysis, knowledge RAG retrieval on decisions

**Phase 4**: Experience Ledger with strategy → outcome learning, long-form hierarchical planning, scene-level parallelism

**Phase 5**: Live GCP validation under authorized budget, golden production suite, human evaluation, benchmark vs. direct Veo prompting

## Definition of Success

Per AGENTS.md, success is NOT:
- Number of Python files or classes
- Sophisticated prompts or chain-of-thought
- High test coverage of scaffolding
- Architectural diagrams

Success IS:
- **A finished film of measurably higher quality than direct model prompting**
- Autonomous brief → deliverable with no manual filmmaking
- Verifiable continuity (same face/location/product across shots)
- Self-rejection of bad footage with successful correction
- Resume after crashes without duplicate paid work
- Honest production reports with evidence, costs, and limitations

## Current Status: BLOCKED

**Blocker**: Broken imports prevent any execution
**Next action**: Fix imports (action 1 above) to establish executable baseline
**After**: Implement vertical slice 1 through to end-to-end spine acceptance
**Authority**: Owner authorization required only for live GCP generation, not for offline implementation work

## Migration Risk Assessment

**Low risk**: Fixing imports, adding new modules (orchestrator, bible, critic) alongside existing code
**Medium risk**: Refactoring pipeline.py to call orchestrator instead of being orchestrator
**High risk**: Deleting existing working intelligence code without verifying replacement works

**Mitigation**: Git branch for AGENTS.md implementation, preserve existing code during refactor, verify offline tests pass at each step, only commit working increments

---

**Recommendation**: Begin vertical slice 1 immediately. This is implementation work, not planning. Each action produces working, tested code. Stop only at genuine blockers (missing credentials, exhausted budget, unavailable dependencies). Continue through crashes and context compaction. Update this assessment and STATE.md after each milestone.
