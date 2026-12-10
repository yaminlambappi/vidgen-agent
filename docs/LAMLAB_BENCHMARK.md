# LAMLAB Live Benchmark — 15-Second Premium Technology Advertisement

**Status:** SPECIFIED, NOT EXECUTED. No paid generation has been run.
Paid execution requires explicit approval and a hard spending cap.

---

## 1. Production brief

A premium 15-second technology company advertisement for LAMLAB.
All facts below come from the client's own brief. Nothing is invented.

| Field | Value |
|---|---|
| Company | LAMLAB |
| Product | AI-powered laboratory automation and data intelligence platform |
| Offer | Free 30-day pilot with full data export and dedicated onboarding support |
| Audience | Research scientists and lab directors at pharmaceutical and biotech companies |
| Tone | Precise, confident, modern |
| CTA | Start your free pilot |
| URL | https://lamlab.example (placeholder — replace with the real domain) |
| Brand colors | #0a1628 (primary), #1a4a8a (secondary), #00d4ff (accent) |
| Duration | 15 seconds |
| Aspect | 16:9 (primary) + 9:16 (secondary) |
| Language | en-US |
| Media | 4 product photographs + logo (saas-1..4.jpg, saas-logo.png — replace with real LAMLAB assets before the live run) |

Brief file: `examples/lamlab.json`

## 2. Campaign strategy (offline intelligence layer)

- **Campaign theme:** Discovery through precision
- **Central insight:** Research scientists lose discovery hours to manual data work; automation returns those hours.
- **Emotional arc:** Recognition of the manual bottleneck → confidence in automation → the freedom to discover.
- **Primary message:** LAMLAB connects instruments, automates workflows, and surfaces the patterns that matter.
- **CTA:** Start your free pilot.

## 3. Creative concept (rank-1 from the intelligence layer)

- **Title:** The Moment of Discovery
- **Central idea:** The specific instant when manual work disappears and discovery arrives, embodied through the platform.
- **Emotional hook:** The precise moment of relief every researcher recognizes — the data assembles itself.
- **Visual metaphor:** A transformation — tangle to clarity — rendered through light and motion, not words.
- **Cinematic language:** Intimate macro close-ups of instruments and screens building to a wide, calm reveal.
- **Narrative arc:**
  1. Opening hook (0–2s): A hand pauses over a keyboard; morning light on the bench.
  2. Rising (2–6s): The tangle of manual data — notes, screens, samples.
  3. Turning point (6–10s): LAMLAB appears quietly; the data resolves.
  4. Payoff (10–13s): The same bench, calm; the scientist looks up.
  5. CTA (13–15s): End card — logo, "Start your free pilot", URL.

## 4. Shot plan (8 shots, 15.0s total)

| # | Beat | Dur | Size | Role | Motion | Purpose |
|---|---|---|---|---|---|---|
| 1 | hook | 1.25s | close_up | macro | push_in | The pause before the work begins |
| 2 | problem | 2.0s | medium | object | pan_right | The manual tangle, wide enough to read |
| 3 | problem | 1.75s | close_up | macro | static | One notebook, one unentered result |
| 4 | solution | 1.0s | medium_wide | object | light_sweep | The platform arrives with the light |
| 5 | solution | 2.25s | medium | object | pull_back | Data assembling itself |
| 6 | proof | 2.25s | close_up | macro | push_in | The pattern that matters, visible |
| 7 | proof | 2.25s | wide | environment | match_cut | The calm bench after |
| 8 | cta | 2.25s | — | end_card | light_sweep | Logo + CTA + URL |

## 5. Audio direction

- **Music:** Bundled CC0 track `forward-motion` (92 BPM) or Lyria original if available (pending live check)
- **Narration:** 15s ads default to music + kinetic text (no voiceover). If voice is preferred, one line: "Every hour of manual data work is an hour not spent discovering."
- **SFX:** whoosh on cuts 2/6, hit on the drop (cut 4), riser into the CTA
- **Mix:** −14 LUFS integrated, true peak < −1.0 dBTP, ducking −12 dB under voice

## 6. Estimated generation cost (planning figures, NOT billing)

Rates: Veo $0.20/s (4s I2V clips), Imagen $0.10/image, Gemini $0.15/call, TTS $0.00003/char.

| Stage | Calls | Estimate |
|---|---|---|
| Keyframes (4 candidates × 8 shots, Imagen) | 32 | $3.20 |
| Veo I2V takes (max 8 clips × 4s) | 8 | $6.40 |
| Gemini planning + evaluation | ~10 | $1.50 |
| Cloud TTS (if voice enabled) | ~4 | <$0.01 |
| **Planned total** | | **~$11.10** |
| Worst case (one full retry round) | | **~$22.20** |

**Hard cap for this benchmark: $25.00 USD.**

## 7. Execution commands

### Dry run first (no paid calls — verify the full flow)

```bash
FILM_MODE=production ALLOW_REAL_GENERATION=true \
python -m vidgen.cli promo \
  --brief examples/lamlab.json \
  --out out/lamlab-benchmark-dry \
  --simulation
```

### Live run — REQUIRES EXPLICIT APPROVAL (hard cap $25)

Stage 1 — keyframes + animatic + voice options (stops for approval):

```bash
export FILM_MODE=production
export ALLOW_REAL_GENERATION=true
export GOOGLE_CLOUD_PROJECT=<your-project>
export GOOGLE_CLOUD_LOCATION=us-central1
export GCS_BUCKET=<your-bucket>
export JOB_BUDGET_USD=25

python -m vidgen.cli promo \
  --brief examples/lamlab.json \
  --out out/lamlab-benchmark \
  --budget-usd 25
```

Review `contact_sheet.jpg`, `animatic.mp4`, `voice_options/`, `plan.json`,
and `cost_report.json`. Then approve:

```bash
python -m vidgen.cli promo \
  --brief examples/lamlab.json \
  --out out/lamlab-benchmark \
  --budget-usd 25 \
  --approve
```

### Pre-flight checklist

1. `gcloud auth application-default login` (or workload identity on Cloud Run)
2. Vertex AI, TTS, Speech-to-Text, and GCS APIs enabled
3. Veo 3.1 access approved for the project
4. Real LAMLAB product photos ≥480×720 px and logo placed in `examples/media/`
5. Real domain in `cta_url`
6. `gs://<bucket>/inputs/` writable

### Success criteria (recorded after the run)

- [ ] Final 15.0s ±0.25s duration in all requested aspect ratios
- [ ] LUFS −14 ±1, true peak < −1.0 dBTP, LRA ≥6 LU
- [ ] ≥6 cuts, hook <1.5s, hold ≤3.0s, frozen frames <5%
- [ ] Keyframe AI evaluations ≥85/100 or corrected to that level
- [ ] No critical defects in final takes
- [ ] Actual spend within the $25 cap (compare Cloud Billing)
- [ ] Human review scores recorded in `docs/benchmark_results/lamlab/`

## 8. What this benchmark will prove

- The production bible and intelligent treatment survive a real brief
- Brand-aware storyboard planning produces on-brief shots
- Multimodal keyframe evaluation runs against real generated images
- Veo takes pass motion QA and AI review in production
- The edit lands at exact duration with compliant audio
- Cost reporting matches the cap

Until this runs and a human reviews the film, no claim of achieved
cinematic quality is made.
