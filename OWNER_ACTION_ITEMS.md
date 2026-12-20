# Owner Action Items: VidGen Phase 2 Execution

**TLDR**: VidGen code is ready. Network is blocked on this machine. Execute on Cloud Shell (5 min setup + 10 min run).

---

## Three Options

### Option 1: Cloud Shell (Recommended) ⭐ EASIEST

**When**: Now  
**How**: 5 minutes  
**What**: Browser-based terminal with guaranteed GCP access  

**Steps**:
1. Go to: https://console.cloud.google.com/
2. Click terminal icon (>_) top right
3. Run these commands:
   ```bash
   cd /tmp && git clone https://github.com/yaminlambappi/vidgen-agent.git
   cd vidgen-agent
   python3 -m pip install -q -e .
   export FILM_MODE=production ALLOW_REAL_GENERATION=true \
     VIDGEN_OWNER_RUN_ID=pilot-20250101 VIDGEN_OWNER_BUDGET_USD=25
   python3 -m vidgen "An artisan pottery vessel catches morning light." \
     --live --duration 15 --tone quiet --out out/pilot-pottery
   ```
4. Wait 10–30 minutes
5. Result: `out/pilot-pottery/master.mp4` (real AI-generated film)

**Pros**: Works 100% (Cloud Shell = GCP access). Takes 5 min. No IT.  
**Cons**: Can't save output easily (download manually).

---

### Option 2: Cloud Run (If You Want Automation)

**When**: After confirming pilot works  
**How**: 15 minutes to deploy  
**What**: Serverless container execution  

**Setup**:
```bash
gcloud run deploy vidgen-pilot \
  --source . \
  --platform managed \
  --region us-central1 \
  --memory 2Gi \
  --timeout 1800 \
  --set-env-vars \
    FILM_MODE=production,\
    ALLOW_REAL_GENERATION=true,\
    VIDGEN_OWNER_RUN_ID=pilot-20250101,\
    VIDGEN_OWNER_BUDGET_USD=25,\
    GOOGLE_CLOUD_PROJECT=vidgen-504817,\
    GCS_BUCKET=gs://vidgen-ag \
  --service-account=vidgen-runner@vidgen-504817.iam.gserviceaccount.com
```

**Result**: Outputs automatically saved to GCS bucket.

---

### Option 3: This Machine (Not Viable Now)

**Problem**: Network is blocked from this machine → cannot reach GCP APIs  
**Wait For**: Either network to be unblocked OR configure VPN/proxy  
**Timeline**: 24+ hours (IT intervention)  

---

## RECOMMENDED: Execute Now on Cloud Shell

### 1. Open Cloud Shell

https://console.cloud.google.com/ → Click terminal icon (>_)

### 2. Copy-Paste This Block

```bash
cd /tmp
rm -rf vidgen-agent
git clone https://github.com/yaminlambappi/vidgen-agent.git
cd vidgen-agent
python3 -m pip install -q -e .
```

### 3. Set Environment Variables

```bash
export FILM_MODE=production
export ALLOW_REAL_GENERATION=true
export VIDGEN_OWNER_RUN_ID=pilot-20250101
export VIDGEN_OWNER_BUDGET_USD=25
export GOOGLE_CLOUD_PROJECT=vidgen-504817
export GCS_BUCKET=gs://vidgen-ag
```

### 4. Run Pilot

```bash
python3 -m vidgen \
  "An artisan pottery vessel catches morning light." \
  --live \
  --duration 15 \
  --tone quiet \
  --out out/pilot-pottery
```

### 5. Wait for Output

```
Generating concepts...        [████████] 100% ( ~15 sec)
Creating keyframes...         [████████] 100% ( ~60 sec)
Generating video...           [████████] 100% (~300 sec)
Reviewing footage...          [████████] 100% (~120 sec)
Assembling film...            [████████] 100% ( ~30 sec)

✓ Production complete: out/pilot-pottery/master.mp4
```

### 6. Download Result

```bash
# In Cloud Shell:
ls -lh out/pilot-pottery/master.mp4

# Then click the "Download" button on that file or:
# View production report:
cat out/pilot-pottery/production_report.json | python3 -m json.tool
```

---

## Expected Output

| File | Size | Purpose |
|---|---|---|
| master.mp4 | 20–50 MB | 15s film, 1920×1080, 24fps |
| production_report.json | 50 KB | Decisions, costs, timeline |
| master_9-16.mp4 | 20–50 MB | Vertical variant |
| master_1-1.mp4 | 20–50 MB | Square variant |
| stems/ | 100 MB | Audio tracks (dialogue, music, ambience, effects) |

---

## Success Criteria (Check These After)

- [ ] master.mp4 exists
- [ ] master.mp4 plays (use ffmpeg or VLC)
- [ ] Duration is 15 seconds ± 0.5s
- [ ] Resolution is 1920×1080
- [ ] Cost in production_report.json ≤ $25
- [ ] Video is not black frames or bar pattern
- [ ] Video shows coherent visual concept (pottery + light theme)
- [ ] Audio is clear and appropriate

**If all 8 are YES**: Phase 2 is verified successful ✅

---

## What to Report Back

After execution completes, tell me:

1. **Did it complete successfully?** (YES / NO / TIMEOUT)
2. **Total cost**: (from production_report.json)
3. **Quality rating** (1–5): (Is the film cinematic and coherent?)
4. **Any errors encountered**: (if applicable)
5. **Approve Phase 3?** (Run 3–5 more productions to establish baselines)

---

## If It Fails

### Error: `Veo timeout`
→ Automatic retry kicks in. If it fails 2x, the system stops.  
→ Run again: `python3 -m vidgen --resume --live --out out/pilot-pottery`

### Error: `Budget exceeded`
→ 15s film with our settings should cost ~$10–15 (well under $25).  
→ If over $25, reduce duration: `--duration 10` instead of `--duration 15`

### Error: `Network timeout` (from local machine)
→ This machine is isolated from GCP. Use Cloud Shell (above).

### Other error
→ Show me the full error message, I'll diagnose.

---

## Questions?

**"Why can't we run this locally?"**  
→ This development machine is network-isolated from GCP. Cloud Shell gives us guaranteed access.

**"Will this actually create a real film?"**  
→ Yes. It will call real Gemini, Veo, Imagen, and other GCP models. Output is real AI-generated video.

**"Why are we using just $25?"**  
→ That's the pilot budget. Enough to test the pipeline. After proving it works, we can run bigger productions with higher budgets.

**"How long will it take?"**  
→ Total: ~40 minutes (5 min setup + 10–30 min production)

**"Can I stop it partway through?"**  
→ Yes. It checkpoints after each stage. Resume with `--resume`.

**"What if the quality is bad?"**  
→ The Critic will detect defects and auto-fix (rewrite prompt, change references, reframe). If it still fails, we iterate.

---

## Next Steps After Pilot

**If pilot succeeds**:
1. Run 3–5 more productions (dialogue, complex motion, music video)
2. Measure Critic accuracy vs. human review
3. Establish cost and quality baselines
4. Compare vs. professional production standards
5. Publish competitive quality assessment

**If pilot fails**:
1. Diagnose failure reason
2. Fix if code issue, or
3. Iterate prompt/parameters if generation issue
4. Retry within budget limits

---

## TL;DR

**Copy-paste this into Cloud Shell**:

```bash
cd /tmp && rm -rf vidgen-agent && git clone https://github.com/yaminlambappi/vidgen-agent.git && cd vidgen-agent && python3 -m pip install -q -e . && export FILM_MODE=production ALLOW_REAL_GENERATION=true VIDGEN_OWNER_RUN_ID=pilot-20250101 VIDGEN_OWNER_BUDGET_USD=25 GOOGLE_CLOUD_PROJECT=vidgen-504817 GCS_BUCKET=gs://vidgen-ag && python3 -m vidgen "An artisan pottery vessel catches morning light." --live --duration 15 --tone quiet --out out/pilot-pottery
```

**Wait 10–30 minutes.**

**Check**: Does `out/pilot-pottery/master.mp4` exist and play?

**If YES**: Phase 2 complete. Report results.

