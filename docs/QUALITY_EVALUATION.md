# Quality Evaluation System

## Overview

VidGen Agent V2 uses a multi-stage quality evaluation system combining:

1. **Technical measurements** — objective, signal-based checks (LUFS, frozen frames, duration, etc.)
2. **Multimodal AI evaluation** — Gemini-based inspection of actual generated content
3. **Motion quality checks** — FFmpeg signalstats analysis of Veo clips

## Evaluation stages

### Stage 1: Keyframe evaluation (`ImageCritic`)

Applied to every generated keyframe before video generation.

**Criteria (0–10 each, weighted):**

| Criterion | Weight | What it assesses |
|---|---|---|
| narrative_relevance | 1.5 | Does the image serve its shot's story purpose? |
| composition | 1.0 | Framing, rule of thirds, negative space |
| cinematography | 1.0 | Camera perspective, depth of field |
| lighting | 1.0 | Motivated source, shadow quality |
| brand_consistency | 1.5 | Color, tone, visual identity alignment |
| product_accuracy | 2.0 | Product correctly represented (highest weight) |
| visual_artifacts | 1.5 | No distortion, watermarks, broken anatomy |
| emotional_impact | 1.0 | Communicates the intended feeling |
| commercial_effectiveness | 1.0 | Would work in an advertisement |

**Acceptance threshold:** 85/100 (configurable via `PROMO_QA_THRESHOLD`)

**Critical defects (auto-reject regardless of score):**
- `broken_anatomy`
- `watermarks_or_text`
- `identifiable_real_person`
- `cartoon_or_cgi_look`
- `severe_visual_artifacts`

**Simulation mode:** Returns 50/100 with `approval_decision=False`.
Real evaluation requires production mode and a Gemini client.

### Stage 2: Motion quality check (`motion_quality_check`)

Applied to every generated Veo clip before it enters the edit.

**Algorithm:** FFmpeg `signalstats` YDIF (frame-to-frame luma difference)

**Faults detected:**
- `frozen footage (N% near-frozen frames)` — YDIF < 0.5 threshold
- `black frames` — blackdetect filter
- `adjacent exposure flicker` — alternating YAVG spike pattern
- `warped or corrupted frame spike` — YDIF spike > 18× median

**Threshold:** 5% near-frozen frames (`MAX_FROZEN_FRAME_PCT`)

### Stage 3: Video take evaluation (`VideoCritic`)

Applied to sampled frames from every Veo take in cinematic mode.

**Criteria (0–10 each, weighted):**

| Criterion | Weight | What it assesses |
|---|---|---|
| narrative_relevance | 1.5 | Does the motion serve the shot's purpose? |
| composition | 1.0 | Framing during motion |
| cinematography | 1.5 | Camera movement quality |
| lighting | 1.0 | Consistency across frames |
| brand_consistency | 1.5 | Identity maintained in motion |
| temporal_stability | 2.0 | No subject morphing or scene discontinuity |
| camera_movement | 1.0 | Intentional, controlled movement |
| physical_plausibility | 1.5 | Objects behave physically correctly |
| visual_artifacts | 2.0 | No warping, flickering, or distortion |
| emotional_impact | 1.0 | Communicates the intended feeling |

**Sampling:** 5 frames at 8%, 30%, 52%, 74%, 92% of clip duration.

**Critical defects (auto-reject):**
- `temporal_discontinuity`
- `severe_warping`
- `broken_anatomy`
- `watermarks_or_text`
- `identifiable_person`
- `completely_frozen`

### Stage 4: Final film technical QA (`evaluate_quality_bar`)

Applied to the assembled final video.

**Checks:**
- Cut count ≥ minimum for duration (12 cuts per 30s)
- Longest shot hold ≤ 3.0s
- Hook duration < 1.5s
- Frozen frames < 5%
- Audio LRA ≥ 6 LU
- Integrated loudness −14 ± 1 LUFS
- True peak < −1.0 dBTP
- Resolution 1080p minimum
- Frame rate 24–30 fps
- Single text layer per shot (no overlap)
- End card does not start with brand name
- At least 1 cut SFX present

## Correction loop

When a generated asset fails evaluation:

1. `CorrectionEngine` diagnoses the defect origin:
   - `brief` — the problem is in the input brief
   - `treatment` — the shot specification is wrong
   - `prompt` — the generation prompt needs revision
   - `reference_image` — the reference image is causing drift
   - `model_capability` — the model cannot produce what's requested
   - `editing` — the defect is in post-production, not generation

2. Only the defect origin is changed. Approved creative constraints are preserved.

3. The asset is regenerated with the revised prompt.

4. After `max_attempts` (default 3), the directive sets `escalate_to_human=True`.
   **Assets are never auto-approved after retry exhaustion.**

5. The best acceptable candidate from all attempts is selected.

## Score calibration

Evaluation scores are AI judgments, not ground truth. They:
- Rank assets within a session
- Gate automatic progression
- Identify defects for the correction loop

They do not:
- Measure creative quality
- Replace human editorial judgment
- Guarantee commercial effectiveness

Human reviewers should override model scores when their judgment differs.
Score confidence levels (`high/medium/low`) indicate the evaluator's
self-assessment of reliability.

## Thresholds and configuration

| Setting | Default | Purpose |
|---|---|---|
| `PROMO_QA_THRESHOLD` | 3.5 (of 5) | Promo QA pass threshold |
| `ACCEPTANCE_THRESHOLD` | 85 (of 100) | Intelligence layer acceptance |
| `MAX_FROZEN_FRAME_PCT` | 5% | Frozen frame rejection limit |
| `MIN_AUDIO_LRA_LU` | 6 LU | Minimum audio loudness range |

## Limitations

1. **No temporal evaluation from stills.** The image critic cannot assess
   motion continuity from static frames alone. Temporal scores from still-only
   evaluation are set at 5/10 with `confidence=low`.

2. **No audio evaluation in multimodal critic.** The image and video critics
   do not evaluate audio quality. Audio is assessed only through technical
   measurements (LUFS, true peak, LRA).

3. **Scores require calibration.** Model-assigned scores have not been
   calibrated against human reviewer ground truth. They are useful for
   relative ranking and threshold gating, but should not be treated as
   absolute quality measures.

4. **Simulation produces neutral scores.** In simulation mode, all critic
   evaluations return 50/100 with `approval_decision=False`. They cannot
   assess generated content that was not actually generated.
