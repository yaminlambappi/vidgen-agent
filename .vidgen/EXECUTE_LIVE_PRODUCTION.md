# Execute Live Production: Recovery Instructions

**Status**: Code is ready. Network is blocked on this machine. Use Cloud Shell to execute.

---

## Quick Start (5 minutes)

### Step 1: Open Cloud Shell

Go to: https://console.cloud.google.com/

Click the terminal icon (>_) in the top right.

### Step 2: Clone Repository

```bash
cd /tmp
git clone https://github.com/yaminlambappi/vidgen-agent.git
cd vidgen-agent
```

(Or, if already cloned:)
```bash
cd /path/to/vidgen-agent && git pull
```

### Step 3: Install Dependencies

```bash
python3 -m pip install -q -e .
```

### Step 4: Set Authorization

```bash
export FILM_MODE=production
export ALLOW_REAL_GENERATION=true
export VIDGEN_OWNER_RUN_ID=pilot-20250101
export VIDGEN_OWNER_BUDGET_USD=25
export GCS_BUCKET=gs://vidgen-ag
```

### Step 5: Execute Pilot Production

```bash
python3 -m vidgen "An artisan pottery vessel catches morning light." \
  --live \
  --duration 15 \
  --tone quiet \
  --out out/pilot-pottery
```

**Expected output** (first execution):

```
Generating concepts...        [████████████████] 100% (15 seconds)
Creating keyframes...         [████████████████] 100% (60 seconds)
Generating video...           [████████████████] 100% (300 seconds)
Reviewing footage...          [████████████████] 100% (120 seconds)
Assembling film...            [████████████████] 100% (30 seconds)
✓ Production complete: out/pilot-pottery/master.mp4
```

---

## Expected Output Files

```
out/pilot-pottery/
├── master.mp4                 # 15s film, 1920×1080, 24fps (H264)
├── master_9-16.mp4            # Vertical variant (1080×1920)
├── master_1-1.mp4             # Square variant (1080×1080)
├── stems/
│   ├── dialogue.m4a
│   ├── music.m4a
│   ├── ambience.m4a
│   ├── effects.m4a
│   └── music_stem.m4a
├── captions.vtt               # Synchronized to narration
├── production_report.md       # Decisions, costs, evidence
├── production_report.json     # Machine-readable
├── contact_sheet.pdf          # Frame samples
└── production.sqlite3         # Audit trail
```

---

## Validation Checklist

After execution completes, verify success:

### 1. File Exists and Plays

```bash
ls -lh out/pilot-pottery/master.mp4
ffmpeg -i out/pilot-pottery/master.mp4 -t 1 -f null - 2>&1 | head -5
```

Expected: File is 20–50 MB, plays without errors.

### 2. Technical Specifications

```bash
ffprobe -v error -select_streams v:0 \
  -show_entries stream=width,height,r_frame_rate,codec_name \
  -of default=noprint_wrappers=1 out/pilot-pottery/master.mp4
```

Expected output:
```
codec_name=h264
width=1920
height=1080
r_frame_rate=24/1
```

### 3. Audio Specifications

```bash
ffprobe -v error -select_streams a:0 \
  -show_entries stream=sample_rate,channels,codec_name \
  -of default=noprint_wrappers=1 out/pilot-pottery/master.mp4
```

Expected output:
```
codec_name=aac (or similar)
sample_rate=48000
channels=2
```

### 4. Cost Report

```bash
cat out/pilot-pottery/production_report.json | python3 -m json.tool | grep -A 20 cost
```

Expected: Total cost ≤ $25 USD

### 5. Cinematic Quality

Watch the film:

```bash
ffmpeg -i out/pilot-pottery/master.mp4 -f sdl -
```

Or download `master.mp4` and play locally.

Assess:
- ✓ Coherent visual concept (not random scenes)
- ✓ Smooth camera/motion (no flicker, artifacting)
- ✓ Lighting continuity across shots
- ✓ Intentional pacing (matches "quiet" tone)
- ✓ Professional audio (clear narration, appropriate music)
- ✓ No visible glitches or watermarks

---

## If Something Fails

### Error: `FILM_MODE not set` or `ALLOW_REAL_GENERATION not set`

```bash
# Verify environment is set:
echo $FILM_MODE $ALLOW_REAL_GENERATION

# Should print: production true

# If not, re-run Step 4 above and retry.
```

### Error: `Budget exceeded`

```bash
# Check estimated cost in proposal.json
cat out/pilot-pottery/proposal.json | python3 -m json.tool | grep estimate

# If > $25, reduce scope:
python3 -m vidgen "An artisan pottery vessel catches morning light." \
  --live --duration 10 --out out/pilot-pottery
# (Shorter duration = fewer shots = lower cost)
```

### Error: `Veo timeout` or `API rate limit`

The video generation call may timeout or hit rate limits. The system will automatically retry (up to 2 attempts).

If after retries:
```bash
# Check production status
python3 -m vidgen --inspect --out out/pilot-pottery

# Resume from checkpoint
python3 -m vidgen --resume --out out/pilot-pottery --live
```

### Error: `Network timeout` (from local machine)

This machine cannot reach GCP APIs. Use Cloud Shell (above steps) or:

```bash
# If on a VPN, disconnect and try again
# If behind corporate proxy, may require special config
# Recommended: Use Cloud Shell (guaranteed to work)
```

---

## Running Additional Productions

Once pilot succeeds, generate more films to establish baselines:

### Dialogue/Character-Driven (30s)

```bash
python3 -m vidgen "Two colleagues debate the best coffee shop. Sarah prefers specialty roasts; James wants convenience. They find common ground at a third place." \
  --live --duration 30 --tone conversational --out out/dialogue-30s
```

### Complex Motion (20s)

```bash
python3 -m vidgen "A surfer catches a perfect wave at dawn, executes a smooth maneuver, and smiles at the horizon." \
  --live --duration 20 --tone energetic --out out/surf-20s
```

### Music Video (45s)

```bash
python3 -m vidgen "Abstract geometric shapes dance with flowing colors, responding to rhythm and harmony." \
  --live --duration 45 --tone rhythmic --out out/music-video-45s
```

Each will show:
- Concept originality
- Continuity and coherence
- Critic accuracy (defect detection)
- Correction ladder effectiveness (if rejects occur)

---

## Cost Tracking

All costs are logged in `production_report.json`:

```json
{
  "cost_ledger": {
    "gemini_concepts": 0.15,
    "imagen_keyframes": 0.80,
    "veo_video_seconds": 8.0,
    "veo_video_cost": 8.00,
    "gemini_critic": 1.50,
    "total_actual": 10.45,
    "total_authorized": 25.00,
    "remaining_budget": 14.55
  }
}
```

---

## Troubleshooting Commands

### View production status
```bash
python3 -m vidgen --status --out out/pilot-pottery
```

### Inspect current state
```bash
python3 -m vidgen --inspect --out out/pilot-pottery
```

### Cancel and restart
```bash
rm -rf out/pilot-pottery
python3 -m vidgen "..." --live --out out/pilot-pottery
```

### Check GCP project and credentials
```bash
gcloud config list
gcloud auth list
gcloud projects list
```

### Monitor Veo operations (if hung)
```bash
gcloud ai operations list --project=vidgen-504817 --region=us-central1
```

---

## Success Criteria

Production is **successful** when:

1. ✅ `out/pilot-pottery/master.mp4` exists and plays
2. ✅ Duration: 15.0 ± 0.1 seconds
3. ✅ Resolution: 1920×1080 (24fps)
4. ✅ Audio: Stereo, 48kHz, −14 ± 1 LUFS
5. ✅ Cost: ≤ $25 USD
6. ✅ No black frames or severe flicker
7. ✅ Cinematic quality: Original concepts, smooth motion, intentional pacing
8. ✅ Variants generated: 9:16, 1:1, stems, captions

If all 8 criteria are met: **Phase 2 is VERIFIED SUCCESSFUL** ✅

---

## What to Report Back

After pilot completes:

1. **Cost breakdown**: Actual spend vs. estimate
2. **Quality assessment**: 1–5 rating on creative dimensions
3. **Any failures**: Defects, timeouts, or quality issues
4. **Critic accuracy**: Did it correctly identify/reject bad footage?
5. **Timeline**: How long each stage took
6. **Next steps**: Approve Phase 3 (additional productions + benchmarking)

---

## Expected Timeline

| Stage | Duration |
|---|---|
| Concepts | 15–30 seconds |
| Keyframes | 60–90 seconds |
| Video generation | 300–600 seconds (5–10 min) |
| Critic review | 120–180 seconds |
| Assembly | 30–60 seconds |
| **Total** | **10–30 minutes** |

---

## Important Notes

- **Budget is a hard ceiling**: If cost reaches $25 during generation, production stops gracefully with status BLOCKED.
- **Resume is automatic**: If a provider call times out, the system will recover the operation ID and resume from checkpoint.
- **No manual approval gates**: All decisions (concepts, takes, music) are autonomous within the brief. Owner authorization is at the global level (VIDGEN_OWNER_RUN_ID), not per-shot.
- **All assets are retained**: Original outputs, operation IDs, model versions, seeds (when available), and costs are logged in production.sqlite3 for auditability.

---

## Questions?

Refer to:
- **Code logic**: `vidgen/cinematic/pipeline.py`
- **Budget enforcement**: `vidgen/cinematic/budget.py`
- **Provider calls**: `vidgen/providers/*.py`
- **Quality standards**: `.vidgen/GROUND_TRUTH_ASSESSMENT.md`

