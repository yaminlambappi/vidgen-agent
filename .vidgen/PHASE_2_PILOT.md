# Phase 2 Live Pilot Execution Plan

**Objective**: Execute the first real GCP-based cinematic production to validate actual output quality and system reliability.

**Budget**: $25 USD maximum (pre-authorized)
**Brief**: 20-second premium cinematic commercial (simplest viable product)
**Production Type**: Product-focused cinematic spot
**Timeline**: Single execution session

---

## Pilot Brief

**Story**: "An artisan pottery vessel catches morning light through a studio window. The light defines its shape."

**Specification**:
- **Duration**: 20 seconds
- **Tone**: Reverent, intimate, crafted
- **Company**: None (fictional study)
- **Genre**: Luxury commercial (slow pacing, detail focus)
- **Platform**: 16:9 primary (1920×1080), 9:16 secondary
- **Features**: 
  - Multiple connected shots (4–6 shots)
  - Coherent visual continuity
  - Professional cinematography
  - Complete audio (voice if applicable, music, effects)
  - Final color grade and titles

**Rationale**:
- Short enough to fit within budget ($25 → ~125 seconds max Veo)
- 20s allows adequate production value without excessive cost
- Luxury product is well-suited to AI generation (texture, light, detail over action)
- Simple narrative (object + light) reduces continuity risk
- Demonstrates full pipeline: concepts → treatment → shots → generation → edit

---

## Production Configuration

### Authorization

**Required environment**:
```bash
export GOOGLE_CLOUD_PROJECT="vidgen-504817"
export GOOGLE_CLOUD_LOCATION="us-central1"
export GCS_BUCKET="gs://vidgen-ag"
export VIDGEN_OWNER_RUN_ID="pilot-pottery-20250101"
export VIDGEN_OWNER_BUDGET_USD="25"
export FILM_MODE="production"
export ALLOW_REAL_GENERATION="true"
```

### Cost Estimate (from Phase 1 planning)

For 20-second commercial:

| Item | Calls | Cost per | Total | Notes |
|---|---|---|---|---|
| Gemini concepts | 1 | $0.15 | $0.15 | Decision only |
| Gemini treatment | 1 | $0.15 | $0.15 | Offline (template) |
| Image keyframes | 20 | $0.04 | $0.80 | 4 candidates × 5 hero shots |
| Veo video | 20 | $0.20 | $4.00 | 4 Veo 8-frame clips → 20s @2 takes |
| Gemini Critic | 10 | $0.15 | $1.50 | 2 passes × 5 hero shots |
| Chirp3-HD voice | 20 | $0.00003 | $0.0006 | Narration (100 chars) |
| Lyria music | 1 | $0.06 | $0.06 | Background score |
| Infrastructure | 1 | TBD | ~$2.00 | Storage, processing |
| **Subtotal** | — | — | **$8.71** | — |
| **Repair reserve** (25%) | — | — | **$2.18** | — |
| **Total planned** | — | — | **$10.89** | — |
| **Authorized budget** | — | — | **$25.00** | 2.3× safety margin |

---

## Production Sequence

### Phase 1: Planning (Free)

```bash
python -m vidgen \
  "An artisan pottery vessel catches morning light through a studio window. The light defines its shape." \
  --duration 20 \
  --tone "reverent, intimate" \
  --plan-only \
  --out out/pilot-pottery
```

**Expected output**:
- proposal.json (estimated cost, direction, authorized=false)
- 20–30 shots planned
- Direction: luxury profile (3.4s/cut pacing, detail focus)
- Treatment: 4–6 hero moments identified

**Checkpoint**: Review and validate plan before spending.

### Phase 2: Live Execution (Paid)

```bash
python -m vidgen --resume --live --out out/pilot-pottery
```

**Pipeline stages** (in order):
1. **Concepts** → 5 options ranked, top selected (Gemini: $0.15)
2. **Treatment** → Shots and structure finalized (offline: $0)
3. **Bible** → Characters, lighting, props locked
4. **Keyframes** → 4 candidates per hero shot (Imagen: $0.80)
5. **Takes** → 2 Veo submissions per hero; critic evaluation (Veo + Gemini: $5.50)
6. **Corrections** → Failed shots escalate (Veo retry: TBD)
7. **Edit** → Assemble, rhythm, platform variants (offline: $0)
8. **Audio** → Voice, music, mix (Chirp + Lyria: $0.06+)
9. **Finish** → Color, titles, delivery (offline: $0)

---

## Success Criteria

### Technical Gates (Must Pass)

- ✅ Resolution: 1920×1080 (16:9), 1080×1920 (9:16)
- ✅ Duration: 20.0s ±0.2s
- ✅ Frame rate: 24fps
- ✅ Audio: 2 channels, 48kHz
- ✅ Loudness: −14 ±1 LUFS
- ✅ True peak: ≤−1 dBTP
- ✅ Decodable: FFmpeg full-file decode success
- ✅ No black frames: <1%
- ✅ No sustained freezes: <10% (>0.5s threshold)

### Creative Gates (Measured, Not Automatic)

- **Originality**: Unique visual concept (not generic AI aesthetic)
- **Cinematography**: Motivated camera movement, intentional framing, lighting continuity
- **Production Design**: Coherent environment, props, lighting (not mismatched elements)
- **Performance/Motion**: Natural subject movement, physics-plausible
- **Continuity**: Spatial logic across shots (match eyelines, screen direction, lighting)
- **Editorial**: Pacing matches genre (luxury = slow, deliberate), rhythm intact
- **Audio**: Voice intelligible, music appropriate, mix professional
- **Commercial Viability**: Would you show this to a client? Would they fund a full campaign based on this quality level?

---

## Fallback Plan (If Budget Exhausted)

**Hard Limit**: Stop all paid calls at $25 USD

**If $25 exhausted mid-shoot**:
1. Mark production BLOCKED (not ACCEPTED)
2. Deliver what was completed (may be partial film or storyboard only)
3. Document exact stage at which spending stopped
4. Analyze cost overage vs. estimates

**Budget protection**:
- Budget governor enforces hard ceiling
- Every operation must fit within remaining funds + 25% buffer
- If next operation would exceed ceiling → denied with reason logged

---

## Real Output Validation

### Inspection Procedure (Post-Render)

If pilot completes:

1. **Watch the film** (actual visual inspection, not automated scoring)
   - Is the story coherent?
   - Are shots connected spatially and temporally?
   - Does lighting make sense?
   - Is motion believable?
   - Is it commercially presentable?

2. **Check production artifacts**:
   - out/pilot-pottery/production_report.json (cost breakdown)
   - out/pilot-pottery/quality_report.json (technical gates)
   - out/pilot-pottery/timeline.json (shot decisions and continuity flags)
   - out/pilot-pottery/captions.srt (dialogue/narration)
   - Actual operation IDs from GCP (for cost reconciliation)

3. **Compare against standards**:
   - Professional commercial (reference): Does ours match, exceed, or fall short?
   - Direct Veo prompt (baseline): Would single-prompt Veo + basic edit be better/worse?
   - Budget efficiency: Cost per second vs. comparable AI production services

4. **Identify limitations**:
   - Any defects that correction ladder couldn't fix?
   - Continuity issues undetected by Critic?
   - Aesthetic choices that feel generic or artificial?

---

## Critic Configuration for Live

**Hero shot threshold**: 7/10 minimum (Luxury profile = 7)
**Standard shot threshold**: 6/10 minimum
**Critic review**: 2-pass multimodal on all hero shots, 1-pass on standard

**Defect taxonomy** (from review.py SHOT dimensions):
1. Identity (product/environment recognition)
2. Motion (smoothness, believability)
3. Composition (framing, subject placement)
4. Lighting (consistency, atmosphere)
5. Continuity (match with adjacent shots)
6. Performance (gesture, movement quality)
7. Intent fulfillment (shot achieves its purpose)
8. Artifacts (glitches, flicker, warping, text errors)

**Rejection triggers**:
- Any dimension < 5 on hero shots
- Any critical defect (severe warp, identity loss, physics violation)
- Frozen frame % > 10%
- Black frame % > 1%

---

## Real Provider Integration Checklist

Before starting:

- [ ] GCP project accessible and billed account active
- [ ] Gemini 4 Carbon accessible (requires specific project allowlist)
- [ ] Veo 3.1 available in us-central1
- [ ] Imagen 3.0 available
- [ ] Chirp 3 HD accessible
- [ ] Lyria 002 available
- [ ] GCS bucket created and writable
- [ ] Service account has permissions (compute, storage, AI services)
- [ ] Budget alerts configured (optional but recommended)

---

## Execution Decision Gate

**Decision Point**: After plan is generated, before spending.

**Owner reviews**:
- Proposed direction (concept, pacing, visual language)
- Estimated cost ($10.89) vs. authorized budget ($25)
- Expected number of shots
- Highest-risk elements (e.g., any special effects, extreme motion)

**Approval options**:
1. **GO**: Execute live production under current plan
2. **MODIFY**: Change brief (duration, tone, complexity) and replan
3. **ABORT**: Cancel without spending

---

## Documentation & Evidence Preservation

**All artifacts retained**:
- Production plan (proposal.json)
- Production report (production_report.json)
- Quality report (quality_report.json)
- Timeline (timeline.json)
- Video files (master + variants)
- Audio stems
- Captions
- Critic reviews (if real)
- GCP operation IDs (for cost verification)
- Journal (SQLite WAL, all state transitions)

**Delivery**:
- Master film: out/pilot-pottery/master.mp4
- Variants: final_16x9.mp4, final_9x16.mp4
- Full production report (all evidence)
- Cost reconciliation (actual vs. estimated)
- Identified limitations (what worked, what didn't)

---

## Success = Actual Film

**NOT success**:
- Tests pass ✗
- Architecture is clean ✗
- Code compiles ✗
- Plan is detailed ✗

**IS success**:
- Real GCP-generated video ✓
- Edited into a coherent film ✓
- Professional quality audio ✓
- Artifact-free output ✓
- Commercially presentable result ✓
- Reproducible execution ✓
- Complete cost tracking ✓

---

## Status

**Ready to Execute**: ✅ All prerequisites met
- GCP credentials available
- Models configured and available
- Budget set ($25 USD)
- Pilot brief defined
- Execution plan clear
- Fallback strategy defined
- Validation procedure established

**Next Action**: Owner authorization → Plan generation → Live execution (if approved)
