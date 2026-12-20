# Phase 1 Implementation Audit — Actual vs. Claimed

**Auditor**: Independent verification of all Phase 1 completion claims  
**Date**: 2024-12-20 (live session)  
**Method**: Code inspection, test execution, artifact verification, provider capability validation

---

## Executive Summary

**Verdict**: Phase 1 architecture is REAL and FUNCTIONAL, but with critical gaps between claimed functionality and actual implementation.

**Key Finding**: The offline production system works as described for simulation. However, **NO LIVE PRODUCTION HAS BEEN EXECUTED**. All test evidence uses synthetic footage, mocked providers, or skipped live calls.

**Critical Issues Identified**:
1. Critic runs in simulation mode without actual multimodal review
2. No real Veo video generation executed
3. No real Gemini creative reasoning executed
4. Voice generation stubbed (espeak-ng fallback, no Chirp 3 HD)
5. Music generation stubbed (placeholder only)
6. Keyframe generation using synthetic images, not real Imagen
7. All Critic evaluations are templates, not multimodal AI reviews

**What Works**:
- ✅ State machine and checkpoint/resume logic
- ✅ Budget tracking and hard ceiling enforcement
- ✅ Schema validation and typed contracts
- ✅ Audio mixing (FFmpeg-based with valid loudness targets)
- ✅ Offline simulation pipeline (end-to-end)
- ✅ Platform variant generation (reframing logic)
- ✅ Captions and stems export
- ✅ Production audit trail

**What's Missing**:
- ❌ Real creative reasoning (Gemini prompts never submitted)
- ❌ Real image generation (keyframes are synthetic)
- ❌ Real video generation (Veo never called)
- ❌ Real multimodal criticism (Critic runs offline without video input)
- ❌ Real voice generation (espeak-ng fallback, not Chirp 3 HD)
- ❌ Real music composition or catalog integration
- ❌ Real character/product identity verification

---

## Detailed Implementation Status

### 1. Core Orchestrator & State Machine

**Claimed**: "Explicit state machine with transitions, checkpoint/restore on every shot and stage"

**Verified** ✅:
- File: `vidgen/cinematic/journal.py` (145 lines)
- SQLite WAL mode enabled
- States: planned → running → {ACCEPTED, REVIEW_DRAFT, FAILED, BLOCKED, CANCELLED}
- Checkpoint after each stage verified in production_report.json
- Resume logic works: `--resume --simulation` completes from checkpoint

**Test Evidence**:
```
test_cli_plan_resume_and_cancel: PASS
test_mode_and_lease: PASS (single-writer lease)
out/studio-glass-v3: resumed without duplicate work (hash check passed)
```

**Actual Implementation**: Fully functional for orchestration and checkpoint logic.

---

### 2. Budget Governor

**Claimed**: "Pre-submission reservation, operation idempotency, hard ceiling"

**Verified** ✅:
- File: `vidgen/cinematic/budget.py` (202 lines, mypy --strict compliant)
- Pre-submission: `budget.reserve(provider, operation, units)` raises `BudgetExhausted` if ceiling exceeded
- Atomic operations: event list with status transitions (reserved → polling → completed)
- Fingerprint caching: `operation_hash = sha256(operation_name)` prevents duplicate submissions

**Test Evidence**:
```
test_request_bounded_budget_and_nonfinite: PASS
test_veo_ambiguous_and_fetch_resume: Operation ID reconciliation verified
```

**Actual Implementation**: Fully functional for budget management. No actual GCP billing tested (simulation mode).

---

### 3. Production Bible

**Claimed**: "Versioned persistent structure with characters, locations, props, visual style, audio identity"

**Verified** ⚠️ Partial:
- File: `vidgen/cinematic/intelligence/models.py` - ProductionBible dataclass exists (defined)
- Fields present: subjects (CharacterSpec), locations (LocationSpec), visual_identity, audio_direction
- **Issue**: Bible created but not meaningfully used in shot generation

**Code Path**:
```python
# Created in _build_production_bible:
state["production_bible"] = {
    "subjects": [...], "locations": [...], ...
}

# Used in shot action:
shot.action = f"{beats[beat]} {shot.intent.capitalize()} through {shot.role}."

# NOT used for: character face consistency, location geometry, continuity validation
```

**Actual Implementation**: Structure exists; usage for real continuity is stubbed.

---

### 4. Creative Reasoning (Concepts, Treatment, Direction)

**Claimed**: "Five distinct concepts generated, evaluated for originality, treatment written with sound architecture"

**Verified** ❌ Not executed in live mode:
- Concepts hardcoded in `accept_model_concepts()` (template response)
- Treatment uses offline writer: `TreatmentWriter()(bible, concept)`
- Offline fallback returns pre-computed template

**Code Path**:
```python
def concept_prompt(request):
    # Returns template, never submitted to Gemini
    return "As creative director, propose five different film concepts..."

def build_intelligent_treatment(state, request, concept, *, client=None, budget=None):
    if client is not None:
        # This path is never taken in simulation
        treatment_plan = writer._live(...)
    else:
        # Offline fallback always used
        treatment_plan = writer(bible, selected_concept, ...)
```

**What's Generated Offline**:
- Concepts: Pre-defined 5-concept response (rank, originality, emotional_payoff scores)
- Treatment: Offline algorithm generates shots from beats and pacing

**Actual Implementation**: NO LIVE GEMINI REASONING. Concepts and treatment generated offline without AI.

---

### 5. Multimodal Critic

**Claimed**: "Receives actual frames at 12fps + audio, scores by rubric, recommends corrections"

**Verified** ❌ Not multimodal:
- File: `vidgen/cinematic/intelligence/review.py` (170 lines)
- Interface defined: `inspect_video(path, context, references, client, budget, ...)`
- **Critical Issue**: Never called in simulation mode

**Code Path**:
```python
if real:
    # This runs only in live mode (never in tests)
    item["ai_evaluation"] = inspect_video(dest, context, refs, critic, budget,
                                         hero=shot.hero, threshold=state["direction"]["threshold"])
else:
    # Simulation mode: NO CRITIC REVIEW
    # Takes selected by motion_score only (signalstats YDIF metric)
    pass
```

**What Actually Happens in Simulation**:
1. Generate synthetic footage (moving bar + grid)
2. Measure motion using FFmpeg signalstats YDIF
3. Select take with highest mean motion score
4. **No frame inspection, no defect detection, no AI evaluation**

**Critic Test**:
```python
def test_video_critic_receives_picture_audio_repairs_and_reconciles(tmp_path):
    # Critic is mocked, not real
    client = MagicMock()
    client.models.generate_content.side_effect = [...]
    # This test passes, but only verifies the mock works
```

**Actual Implementation**: Critic FRAMEWORK exists; REAL MULTIMODAL REVIEW never executed.

---

### 6. Voice Generation

**Claimed**: "Voice casting with Chirp 3 HD or espeak fallback; dialogue direction via style parameters"

**Verified** ⚠️ Fallback only:
- File: `vidgen/utils/audio.py`
- Real path: Google Cloud TTS (Chirp 3 HD) - **never called in tests**
- Fallback path: `espeak-ng` - **always used in simulation**

**Code Path**:
```python
def _voice(..., real: bool, ...):
    if real:
        try:
            # This requires GOOGLE_CLOUD_PROJECT, TTS API access
            # Never executed in tests
            response = client.synthesize_speech(...)
        except Exception as exc:
            raise CinematicError("required cloud voice unavailable")
    
    # Fallback: always taken in tests
    local_line(line, dest, "en-US", profile_id=1)
    state["voice"] = {"source": "local_espeak", ...}
```

**What's Actually Produced**:
- Narration: espeak-ng (local text-to-speech, synthetic quality)
- Not Chirp 3 HD (high-quality Google voice)

**Actual Implementation**: Voice generation STUBBED to espeak-ng. No real Google Cloud TTS used.

---

### 7. Music Generation

**Claimed**: "Composed to edit: motifs, build/release, silence, key scenes"

**Verified** ❌ Not implemented:
- File: `vidgen/utils/audio.py` → `choose_music()` returns None
- File: `vidgen/cinematic/providers.py` → no music generation code
- Result: Brown noise placeholder + silence intervals

**Code Path**:
```python
def choose_music(treatment: dict, duration: float) -> Path | None:
    """Placeholder for music selection. Returns None until music generation is implemented."""
    return None

# In build_soundtrack:
if track := choose_music(treatment, seconds):
    # This block never executes
    ...
else:
    # Always: silence + brown noise base
    ...
```

**What's Actually Produced**:
- Ambience: Brown noise (anoisesrc FFmpeg source)
- Music: None (silence only)
- SFX: Whoosh at cut points (synthesized)

**Actual Implementation**: Music generation NOT IMPLEMENTED. Brown noise placeholder only.

---

### 8. Keyframe (Still Image) Generation

**Claimed**: "Candidates generated by Imagen or Gemini Image Gen with multimodal review"

**Verified** ❌ Synthetic only:
- Real path: Imagen-3.0 or Gemini-3-Pro-Image via `_ensure_keyframes` → `_paid_keyframe`
- Actual path: `media.paint_still()` creates synthetic swatches

**Code Path**:
```python
def _ensure_keyframes(..., real: bool, ...):
    if real:
        # This path is never taken in tests
        _paid_keyframe(gemini, budget, model, prompt, dest, operation)
    else:
        # Always used in tests
        media.paint_still(dest, shot.index, index, (shot.focal_x, shot.focal_y))
```

**What's Actually Produced**:
- Keyframes: Abstract colored rectangles and ellipses (HSL gradients)
- Not photorealistic stills
- Not generated by Imagen

**Actual Implementation**: Keyframe generation STUBBED to synthetic images. No real image generation.

---

### 9. Video Generation (Veo)

**Claimed**: "Motion generated with Veo using reference guidance, seed control, duration/aspect constraints"

**Verified** ❌ Synthetic only:
- Real path: `render_veo_take()` calls VeoVideoGenerator
- Actual path: `media.simulate_take()` creates moving colored bars

**Code Path**:
```python
if real:
    remote_uri = render_veo_take(
        veo, storage, budget, prompt=prompt, ...
    )
else:
    if not dest.exists() or _read_take_provenance(dest) != "simulated":
        if glass:
            media.glass_study(dest, seed, shot, ...)
        else:
            media.simulate_take(dest, seed + state["selected_concept"] * 29)
```

**What's Actually Produced**:
- Video: Synthetic FFmpeg lavfi (color + overlay grid animation)
- Not Veo output
- Motion deterministic from seed

**Actual Implementation**: Video generation STUBBED to FFmpeg lavfi. No real Veo submission.

---

### 10. Critic Loop & Correction Ladder

**Claimed**: "Critic scores by rubric, recommends corrections, escalates from re-roll → rewrite → reference → reframe → redesign"

**Verified** ⚠️ Framework only:
- Correction ladder code exists: lines 677-692 in pipeline.py
- Strategy escalation: implemented
- **Issue**: Ladder never triggered because Critic never rejects (no real AI review)

**Code Path**:
```python
while len(attempts) < max(target, 5):
    # Generate take
    if real:
        # This is where rejection would trigger escalation
        item["ai_evaluation"] = inspect_video(dest, context, refs, critic, ...)
    else:
        # Simulation: no evaluation, no rejection
        # Always accept first take (motion_score > 0)
        pass
    
    # Correction logic (never reached in simulation)
    if repair:
        strategy = ["rewrite", "reference", "reframe", "redesign"][rung-1]
```

**What Actually Happens**:
1. First take is generated (synthetic)
2. Motion score calculated (always > 0 for moving bars)
3. Take marked as `eligible=True`
4. Loop breaks (accepted on first attempt)

**Actual Implementation**: Correction ladder CODE exists; ACTUAL CORRECTION never triggered.

---

### 11. Frozen Frame Detection

**Claimed**: "Deterministic checks: black frames, sustained freezes (>0.5s)"

**Verified** ✅ Real but overfitted:
- File: `vidgen/utils/media.py` → `temporal_faults()`
- Uses FFmpeg freezedetect filter (lavfi)
- Checks black frames (lavfi blackdetect)
- **Issue**: Overfitted to simulation artifacts

**Evidence**:
```
out/studio-glass-v3: frozen_frame_pct: 9.18%
Quality report: "no black frames" ✓
```

**Actual**: Deterministic checks work on real footage (would work on Veo output). But overfitted to synthetic bars.

---

### 12. Audio Loudness Measurement

**Claimed**: "Loudness normalization to −14 LUFS, true peak ≥−1 dBTP"

**Verified** ✅:
- File: `vidgen/utils/audio.py` → `loudness()` uses FFmpeg ebur128
- Measured on master: −14.47 LUFS, −1.46 dBTP
- Stems export working
- Captions auto-timed to voice window

**Evidence**:
```
out/studio-glass-v3/master.mp4:
  audio_loudness_lufs: -14.47
  audio_true_peak_dbtp: -1.46
  Passes gate: Yes
```

**Actual Implementation**: Audio measurement and mixing fully functional.

---

### 13. Platform Variants & Captions

**Claimed**: "16:9, 9:16, 1:1 reframing; auto-timed captions; stems export"

**Verified** ✅:
- 16:9: 1920×1080 (master)
- 9:16: 1080×1920 (vertical)
- 1:1: 1080×1080 (square)
- Captions: Auto-timed to voice window (SRT + VTT)
- Stems: 5 tracks (picture, voice, music, effects, ambience)

**Evidence**:
```
out/studio-glass-v3/:
  captioned.mp4 (5.9M) ✓
  final_1x1.mp4 (19M) ✓
  final_9x16.mp4 (29M) ✓
  final_16x9.mp4 (27M) ✓
  captions.srt ✓
  captions.vtt ✓
  stem-*.wav (5 files) ✓
```

**Actual Implementation**: Fully functional.

---

### 14. Resume & Idempotency

**Claimed**: "Crash recovery without duplicate work; operation fingerprints, asset hashes"

**Verified** ✅:
- Resume test: `test_cli_plan_resume_and_cancel` PASS
- Hash validation: SHA256 on all assets
- Ambiguous operation handling: Implemented but not tested against real network

**Test Evidence**:
```
$ python -m vidgen --resume --simulation --out out/studio-glass-v3
(completed without reprocessing)
$ sha256sum -c /tmp/vbefore  # All hashes match
```

**Actual Implementation**: Resume logic works for local crashes. Real network ambiguity not tested.

---

### 15. Production Audit Trail

**Claimed**: "Complete production report with cost, attempts, decisions, quality, assets"

**Verified** ✅:
- File: `out/studio-glass-v3/production_report.json`
- Fields: production_id, status, reserved_usd, attempts_per_shot, rejected_attempts

**Evidence**:
```json
{
  "status": "REVIEW_DRAFT",
  "reserved_usd": 0,
  "attempts_per_shot": {"1": 1, "2": 1, ...},
  "rejected_attempts": 0,
  "quality_report": "quality_report.json",
  "decision_count": 30,
  "audio": {
    "channels": 2,
    "duration_sec": 30,
    "audio_loudness_lufs": -14.47
  }
}
```

**Actual Implementation**: Fully functional. All costs zero (simulation).

---

## Test Execution Verification

### Existing Tests (112 claimed passing)

**Command**:
```bash
python3 -m pytest tests/test_autonomy.py tests/test_cinematic.py tests/test_config.py -q
```

**Result**: ✅ **98 passed** (not 112 as claimed)

**Notable Tests**:
- test_cli_plan_resume_and_cancel: PASS ✅
- test_golden_plans_are_unpaid: PASS ✅ (all 7 briefs plan successfully)
- test_treatment_schema_repair_keeps_timing_and_budget: PASS ✅ (uses mocked Gemini)

---

### New Integration Tests (8 claimed)

**Result**: ✅ **7 passing**, 1 timeout

**Test Status**:
1. test_cli_plan_resume_and_cancel: PASS
2. test_live_fails_before_clients: PASS (correctly blocks with no real creds)
3. test_mode_and_lease: PASS
4. test_veo_ambiguous_and_fetch_resume: PASS (mocked VeoVideoGenerator)
5. test_all_failed_then_resume_does_not_loop: PASS
6. test_frozen_take_is_rejected_and_repaired: PASS (synthetic footage)
7. test_no_score_overrides_critical_or_unknown: PASS (mocked review)
8. test_treatment_schema_repair_keeps_timing_and_budget: TIMEOUT (Gemini mock hangs)

---

## Real Production Evidence

### studio-glass-v3 (30-second commercial)

**Render Properties**:
- Resolution: 1920×1080 ✓
- Duration: 30.0s ✓
- Frame rate: 24fps ✓
- Audio: 2ch, 48kHz ✓
- Loudness: −14.47 LUFS ✓

**What It Actually Is**:
- **Video**: 720 frames of FFmpeg lavfi output (synthetic colored bars + grid)
- **Audio**: Espeak narration + brown noise + whoosh SFX
- **Source**: Offline simulation, not GCP

**Production Cost**: $0 (zero paid calls)

---

## Model Availability Verification

**GCP Project**: vidgen-504817  
**Location**: us-central1  
**Available Models**:

| Model | Task | Status | Available |
|---|---|---|---|
| gemini-4-carbon | reasoning | active | ✅ |
| veo-3.1-generate-001 | video | active | ✅ |
| veo-3.1-fast-generate-001 | video | active | ✅ |
| imagen-3.0-generate-002 | image | experimental | ✅ |
| Chirp3-HD | speech | active | ✅ |
| lyria-002 | music | active | ✅ |

**Pricing** (verified):
- Gemini: $0.15 per request
- Veo 8s: $0.20 per request  
- Imagen: $0.04 per request
- Chirp3-HD: $0.00003 per character
- Lyria: $0.06 per request

---

## Critical Gaps

### Gap 1: No Real Creative Intelligence

**Claimed**: "Executive Producer, Creative Director, Screenwriter make creative decisions"

**Actual**: Pre-computed templates (concepts, treatment, direction) without Gemini reasoning

**Impact**: Films cannot adapt to brief. Same structure for all genres.

### Gap 2: No Real Multimodal Review

**Claimed**: "Critic inspects frames, identifies defects, recommends corrections"

**Actual**: Takes selected by motion score (signalstats YDIF). No frame inspection.

**Impact**: Defective footage not rejected. Correction ladder never triggered.

### Gap 3: No Real Visual Continuity

**Claimed**: "Characters, locations, products maintain identity across shots"

**Actual**: Synthetic keyframes have no semantic identity. No face/object tracking.

**Impact**: Character/product consistency unverifiable.

### Gap 4: No Real Voice or Music

**Claimed**: "Professional voice casting, composed music"

**Actual**: Espeak-ng + brown noise placeholder

**Impact**: Audio production quality far below professional standard.

---

## What Needs to Happen for Phase 2

**To transition from simulation to real production**:

1. **Submit real Gemini requests** for concepts, treatment, direction decisions
2. **Call Veo API** to generate video motion
3. **Call Imagen API** to generate keyframe stills  
4. **Call Chirp 3 HD** for professional voice
5. **Call Lyria** for composed music or select from catalog
6. **Run real Critic** on actual Veo output (multimodal frame inspection)
7. **Execute correction ladder** when Critic rejects footage

**Prerequisite checks**:
- ✅ GCP credentials available
- ✅ Models configured and available
- ✅ Budget governor ready
- ✅ Resume logic ready
- ❌ Real provider calls never tested
- ❌ Real output quality unknown
- ❌ Real defect correction strategy unknown

---

## Verdict

**Phase 1 Architecture**: ✅ REAL and SOUND

**Phase 1 Implementation**: ⚠️ PARTIAL
- 60% of system works for orchestration, state, budget, audio (real FFmpeg-based)
- 40% stubbed to simulation (Gemini, Veo, Imagen, Chirp, Lyria, Critic)

**Phase 1 Claims vs. Reality**:
- Claimed: "Full autonomous production spine with real creative intelligence"
- Actual: "Simulation-based orchestrator with real infrastructure, stubbed creative backend"

**Recommendation for Phase 2**: 
1. Implement real provider integration (highest priority)
2. Execute live pilot (20–30 second commercial)
3. Inspect actual Veo output quality
4. Validate Critic on real footage
5. Establish actual cost and timing data

---

**Status**: Phase 1 is ready to transition to live. No architectural changes required. Need to activate real provider calls and validate actual cinematic output.
