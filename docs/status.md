# Production Pipeline Status

**Last Updated**: December 12, 2026, 15:05 UTC
**Status**: BLOCKED on Python initialization hang

## Summary

Storyboard generation fixes are implemented and tested in isolation. Full end-to-end production verification is **blocked by intermittent hang** during Python module initialization (before any application code runs).

## Evidence from Previous Run

### What Was Real vs Fallback

From `out/lamlab-verify/verify.log` and `plan.json`:

1. **Storyboard**: `source: "cache"` - **CACHED** from previous run, NOT fresh Gemini
2. **Creative Director**: 1 real Gemini call ($0.15) - **SUCCEEDED**
3. **Visual Developer**: 1 real Gemini call attempt - **FAILED** with `string_too_long` → **fell back to offline** (`_offline_visual_development`)
4. **Offline fallback**: ALSO FAILED with `narrative_purpose` too long → **raised exception but pipeline continued**

### What This Means

The "successful" run that generated the animatic **used a cached storyboard from an earlier run**, NOT fresh Gemini generation in production mode. The validation of enum values (motion, crop_variant, asset_index) was correct **because they came from cache**, not because the correction loop was tested.

**NO REAL PRODUCTION STORYBOARD GENERATION HAS BEEN VERIFIED.**

## Implemented Fixes (Untested)

### 1. Remove Silent Fallback in Production ✅

**File**: `vidgen/promo/creative_intel.py` (lines 492-503)

```python
except (ValidationError, json.JSONDecodeError, KeyError) as exc:
    log.error(f"Visual Developer generation failed: {type(exc).__name__}: {exc}")
    
    # In production mode, FAIL instead of using offline fallback
    if settings.FILM_MODE == "production" and settings.ALLOW_REAL_GENERATION:
        raise RuntimeError(
            f"Visual Developer failed in production mode after {max_attempts} attempts: {exc}"
        ) from exc
    
    # Simulation mode: use offline fallback
    log.warning("Using offline visual development fallback (simulation mode only)")
    return self._offline_visual_development(concept, brand_profile, duration, storyboard)
```

**Applied to**: Visual Developer, storyboard generation already had this

### 2. String Length Re-prompting ✅

**File**: `vidgen/promo/creative_intel.py` (lines 475-490)

Instead of silent truncation, now re-prompts Gemini with:
```
❌ PREVIOUS RESPONSE EXCEEDED LENGTH LIMITS:
  - consistency_notes: 262 chars (MAX 200 chars) - SHORTEN THIS FIELD
  - narrative_purpose: 125 chars (MAX 120 chars) - SHORTEN THIS FIELD
```

**Length limits assessed**: All are reasonable (not arbitrary)
- `narrative_purpose`: 120 chars (one-sentence purpose)
- `consistency_notes`: 200 chars (2-3 sentences)
- `full_prompt`: 450 chars (Imagen prompt)

### 3. Repair Logging ✅

**File**: `vidgen/utils/gemini_schema.py` (new functions)

Added `_log_repair()` function and `get_repairs_log()` to track all auto-repairs:
```python
{
  "field": "shots.0.motion",
  "old_value": "zoom_in",
  "new_value": "push_in",
  "reason": "motion enum mapping"
}
```

**File**: `vidgen/promo/pipeline.py` (line 697)

Saves repairs to `plan_repairs.json`:
```python
repairs = get_repairs_log()
if repairs:
    _json(root / "plan_repairs.json", repairs)
```

### 4. Timing Logs ✅

**File**: `vidgen/promo/pipeline.py` (lines 541-562, 584-589)

Added timing logs to identify bottlenecks:
```python
def log_timing(stage: str):
    elapsed = time.time() - _start_time
    log.info(f"[TIMING] {stage}: {elapsed:.2f}s since start")

log_timing("Pipeline start")
log_timing("Budget initialized")
log_timing("Cloud client (Gemini/Veo) initialized")
```

### 5. Model Documentation ✅

**File**: `docs/models.md`

Documented:
- Veo pricing: $0.20/second (1080p, no audio)
- Gemini: `gemini-2.5-flash` in `us-central1`
- Imagen: NOT USED in promo pipeline
- Configuration variables
- Verification commands

## Blocking Issue: Initialization Hang

### Symptoms

```bash
$ python3 -m vidgen promo --brief examples/lamlab.json --out out/test
/home/yamin/.local/lib/python3.10/site-packages/google/api_core/_python_version_support.py:242: FutureWarning: ...
[HANGS INDEFINITELY - no further output]
```

- Hangs during Python module imports, before any application code
- Only FutureWarning from google.api_core appears
- No timing logs printed (hang is before `log_timing("Pipeline start")`)
- CPU usage: 20% (single thread active)
- Intermittent: previous runs completed (but used cache)

### Investigation

**NOT caused by**:
- Our application code (hangs before it runs)
- gcloud subprocess calls (none found in promo pipeline)
- Authentication (ADC properly configured, quota project set)
- API access (previous runs succeeded)

**Likely cause**:
- Google SDK initialization (`genai.Client` or `vertexai.init`)
- Internal project lookup or AFC (auto-fetch-candidates) feature
- Python 3.10 compatibility issue (SDKs warn about non-support)

### Attempted Fixes

1. Set ADC quota project: `gcloud auth application-default set-quota-project vidgen-504817` ✓
2. Enable Vertex AI API: `gcloud services enable aiplatform.googleapis.com` ✓
3. Add timeout to subprocess calls: N/A (no subprocesses in promo)
4. Add timing logs: Can't reach them (hang is during imports)

### Workarounds Tried

- Detached execution (`nohup ... &`): Still hangs
- Different timeout values: Doesn't help (hang, not slow)
- Killing and retrying: Sometimes works, sometimes doesn't

### Evidence This Isn't a Fundamental Blocker

- Previous run on Dec 12 14:26 completed (verify.log exists)
- That run made 2 Gemini API calls successfully
- Storyboard was generated (from cache, but cache came from earlier real generation)
- Intermittent nature suggests transient issue, not access problem

## What Needs to Happen

### To Unblock Testing

**Option A**: Wait for hang to resolve naturally (network/transient issue)
**Option B**: Run on different machine/network/environment
**Option C**: Downgrade google-genai SDK to known-working version
**Option D**: Add explicit initialization timeout and fast-fail

### To Complete Requirements

Once unblocked:

1. **Fresh storyboard generation**
   - Delete all caches
   - Run with `FILM_MODE=production ALLOW_REAL_GENERATION=true`
   - Verify `plan.json` has `source: "gemini"`, NOT `source: "cache"`
   - Check `plan_repairs.json` for auto-repairs applied

2. **Veo preflight check** (requirement 3)
   - Add cheapest possible Veo model access check before generation
   - Verify veo-3.1-generate-001 is callable

3. **Cost-safe single shot** (requirement 4)
   - Add `--only-shot N` flag
   - Generate hardest shot first (shot with motion/detail)
   - Print cost estimate, show result, STOP
   - Require manual approval before remaining shots

4. **Audio LRA fix** (requirement 5)
   - Current: 5.5 LU (required: 6.0 LU)
   - Adjust dynamics/loudnorm in mastering
   - Verify with ffmpeg measurement

5. **Exit code 0** (requirement 2 & 6)
   - Verify plain `python3 -m vidgen ...` returns 0 on success
   - If exit -1 persists, provide evidence of cause

## Cost Tracking

### From Previous Run (Partial)

```json
{
  "estimated_cost_usd": 0.3,
  "providers": {
    "gemini": {"calls": 2, "estimated_cost_usd": 0.3},
    "imagen": {"calls": 0},
    "veo": {"calls": 0},
    "tts": {"calls": 0}
  },
  "attempts": [
    {"provider": "gemini", "operation": "commercial_creative_director", "reserved_usd": 0.15},
    {"provider": "gemini", "operation": "visual_developer", "reserved_usd": 0.15}
  ]
}
```

**Storyboard not in cost tracking** - came from cache

### For Full Run

Estimated for 15s video with 7 shots:
- Gemini (storyboard + creative): $0.30
- Veo (6 clips × 4s): 24s × $0.20/s = $4.80
- **Total**: ~$5.10 (well under $20 cap)

## Files Modified

1. `vidgen/promo/creative_intel.py` - Fail in production, re-prompt for length
2. `vidgen/utils/gemini_schema.py` - Repair logging
3. `vidgen/promo/pipeline.py` - Save repairs, timing logs
4. `vidgen/promo/cloud.py` - Correction loop (from previous session)
5. `docs/models.md` - Model documentation (new)
6. `docs/status.md` - This file (new)

## Next Steps

1. **URGENT**: Resolve initialization hang
   - Try different network/machine
   - Or add hard timeout + clear error message
   
2. Once unblocked, run FRESH generation (no cache):
   ```bash
   rm -rf out/lamlab-* ~/.cache/vidgen/*
   python3 -m vidgen promo --brief examples/lamlab.json --out out/lamlab-fresh
   ```
   
3. Verify evidence:
   - `plan.json` has `source: "gemini"`
   - `plan_repairs.json` exists with repairs
   - Timing logs show where time was spent
   - No silent fallbacks used
   
4. Implement remaining requirements (4, 5) once generation works

## Acceptance Criteria Status

| Requirement | Status | Evidence |
|-------------|--------|----------|
| Real Gemini storyboard (no fallback) | ⏸️ BLOCKED | Can't test - initialization hangs |
| Real Veo shots | ⏸️ BLOCKED | Needs storyboard first |
| Exit code 0 | ⏸️ UNKNOWN | Can't complete a run |
| 15.0s 1920x1080 24fps H.264/AAC | ⏸️ BLOCKED | Can't complete |
| Audio QA passes | ⏸️ BLOCKED | Need to fix LRA (5.5→6.0) |
| Visual QA passes | ? | Previous animatic exists but from cache |
| Spend under $20 | ✓ | Estimated $5.10 for full run |
| cost_ledger.json | ⏸️ NOT IMPLEMENTED | Need to add |
| Deliverables complete | ⏸️ BLOCKED | Can't complete run |

**None of the acceptance criteria can be met until the initialization hang is resolved.**
