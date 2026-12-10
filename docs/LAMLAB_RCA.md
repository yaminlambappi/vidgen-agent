# LAMLAB Benchmark Root-Cause Analysis

**Date:** December 10, 2024  
**Commercial Status:** NOT COMMERCIALLY ACCEPTABLE  
**Technical Status:** Pipeline executed successfully, outputs generated  
**Assessment:** Creative and quality control systems failed

---

## Critical Failures Observed

### 1. BRAND INTEGRITY FAILURE — WRONG LOGO
**Observation:** Tandem Glint logo appears instead of LamLab  
**Root Cause:**
- Brief specified `logo: media/saas-logo.png` (placeholder file)
- No validation that placeholder assets match requested company
- Pipeline has no brand identity verification layer
- End card compositor blindly uses whatever logo path is provided
- **Impact:** Total brand integrity failure — uncommercial output

**Code Location:**
- `vidgen/promo/compositor.py::end_card()` — renders logo without validation
- `vidgen/promo/brief.py::prepare_assets()` — loads assets without brand checks

### 2. VISUAL REPETITION — SAME INTERFACE REPEATED
**Observation:** Almost every shot uses the same generic software interface  
**Root Cause:**
- Brief provided only 4 placeholder images (`saas-1.jpg` through `saas-4.jpg`)
- Storyboard assigned `asset_index` values that reuse the same 4 images across 8 shots
- No Imagen keyframe generation occurred (pipeline only generates when NO images provided)
- **Asset assignment in plan.json:**
  - Shot 1: asset 1
  - Shot 2: asset 2
  - Shot 3: asset 3
  - Shot 4: asset 4
  - Shot 5: asset 1 (REPEAT)
  - Shot 6: asset 2 (REPEAT)
  - Shot 7: asset 3 (REPEAT)
- **Impact:** Visual monotony, no storytelling progression

**Code Location:**
- `vidgen/promo/pipeline.py::_initial_pictures()` — only uses brief.images, never generates
- `vidgen/promo/cloud.py::plan()` — Gemini storyboard assigns asset_index but doesn't know images are generic placeholders

### 3. NO CREATIVE CONCEPT — GENERIC MOTION VARIATIONS
**Observation:** No meaningful visual storytelling, just camera movements on static images  
**Root Cause:**
- No Creative Director role in intelligence layer
- Storyboard generation has only one concept: beat-synced cuts with varied camera motion
- Visual prompts are template strings: "Dynamic [motion] commercial shot showcasing [product], [tone] lighting"
- Example from plan.json:
  ```
  Shot 1: "Dynamic push in commercial shot showcasing AI & software studio specializing in intelligent automation and custom AI solutions, Sophisticated, innovative, precise lighting."
  Shot 2: "Dynamic pan right commercial shot showcasing AI & software studio specializing in intelligent automation and custom AI solutions, Sophisticated, innovative, precise lighting."
  ```
- These are MOTION DESCRIPTIONS, not SCENE DESCRIPTIONS
- **Impact:** No narrative, emotional arc, or cinematic vision

**Code Location:**
- `vidgen/promo/cloud.py::plan()` — passes client images but no visual development instructions
- `vidgen/cinematic/intelligence/roles.py` — no Creative Director, Concept Designer, or Visual Development roles in promo pipeline

### 4. GEMINI STORYBOARD FAILURE — SILENT FALLBACK
**Observation:** Log shows "Gemini storyboard fallback: RuntimeError"  
**Root Cause:**
- `vidgen/promo/pipeline.py::_plan()` catches ALL exceptions with generic `except Exception`
- Only logs exception TYPE, not message or traceback
- Silently falls back to `offline_plan()` (hardcoded template)
- Actual error cause unknown (could be: schema mismatch, Gemini API error, timeout, rate limit)
- **Impact:** Creative degradation masked as success, no AI creative direction applied

**Code Location:**
```python
# vidgen/promo/pipeline.py:87-91
try:
    plan = cloud.plan(brief, assets.images, assets.posters, brand_context=brand_context)
    # ...
except Exception as exc:
    log.warning("Gemini storyboard fallback: %s", type(exc).__name__)
return offline_plan(brief, bpm=bpm), "local"
```

**Hypothesis on RuntimeError:**
- Likely: Gemini response doesn't match Storyboard schema (extra fields, type mismatch)
- Possible: Timeout during large prompt with 4 images + brand context
- Less likely: API rate limit (would be a different exception)

### 5. MULTIMODAL QA MISSED BRANDING DEFECTS
**Observation:** VideoCritic scored 4-5/5 on all clips, didn't detect wrong logo or generic imagery  
**Root Cause:**
- VideoCritic evaluates 6 dimensions: anatomy, flicker, relevance, realism, text, safety
- NO dimension for brand accuracy
- NO dimension for commercial appeal or creative originality
- NO dimension for visual repetition across shots
- Scoring is per-clip, not per-commercial (doesn't see the whole narrative)
- **Example from qa_report.md:**
  ```
  Shot 1 (take 2):
    relevance: 5/5 — The visual depicts a software interface, which is highly relevant to an AI and software studio
    brand_safety: 5/5 — The content is a generic, professional software interface, completely brand-safe
  ```
  - "Generic" interface scored 5/5 relevance!
  - Wrong logo wasn't detected

**Code Location:**
- `vidgen/promo/qa.py::Rubric` — only defines 6 technical dimensions
- `vidgen/promo/cloud.py::review()` — passes per-shot context, no brand validation
- `vidgen/cinematic/intelligence/roles.py::VideoCritic` — focused on technical defects, not creative quality

### 6. REPETITIVE TEXT OVERLAYS
**Observation:** Generic caption boxes, repeated slogans  
**Root Cause:**
- Compositor uses generic text rendering (white rectangles with black text)
- Headlines from brief are reused across multiple shots (Shot 1 & 5 both use "Intelligence, Engineered.")
- No art direction on typography, no brand-specific text treatment
- **Impact:** Amateur-looking overlays

**Code Location:**
- `vidgen/promo/compositor.py::_render_text()` — basic PIL text drawing
- `vidgen/promo/storyboard.py::_kinetic_headlines()` — just returns brief.headlines unchanged

### 7. IRRELEVANT EFFECTS (SMOKE/STEAM)
**Observation:** Shot 7 has "steam" effect that's irrelevant to AI software  
**Root Cause:**
- Offline storyboard template hardcodes motion types per slot:
  ```python
  ("proof", 2.25, "match_cut", "steam", "riser"),
  ```
- "Steam" is a visual effect placeholder from the template, not a creative choice
- Gemini storyboard would have selected better effects, but it failed
- **Impact:** Disconnected visual language

**Code Location:**
- `vidgen/promo/storyboard.py::offline_plan()` lines 183-212 — hardcoded template

### 8. VEO BUDGET CEILING HIT PREMATURELY
**Observation:** Cost report shows "veo call ceiling reached" after only 8 clips, with $18.15 budget remaining  
**Root Cause:**
- Budget enforcement uses `MAX_VEO_CLIPS` setting (default 8), not actual dollar budget
- Settings: `MAX_VEO_CLIPS = int(os.getenv("MAX_VEO_CLIPS", "8"))`
- Actual spend: $6.85 of $25 budget (27%)
- **Why ceiling was hit:**
  - 6 initial Veo calls (shots 1, 2, 3, 5, 6, 7)
  - 2 regeneration calls (shot 1 take 2, shot 2 take 2)
  - Total: 8 calls = MAX_VEO_CLIPS limit
- Shot 2 and shot 5 needed 3rd regenerations but were blocked by clip count, not cost
- **Impact:** Correction loop stopped too early, fell back to Ken Burns instead of fixing defects

**Code Location:**
- `vidgen/config.py:51` — `MAX_VEO_CLIPS = int(os.getenv("MAX_VEO_CLIPS", "8"))`
- `vidgen/promo/budget.py` — counts API calls, doesn't track remaining dollar budget for dynamic limits

---

## Architecture Gaps

### Missing: Brand Identity Validation
- No `BrandValidator` role
- No asset→company mapping check
- No logo verification against company name
- No URL/tagline consistency check

### Missing: Creative Director
- No concept generation
- No creative evaluation (originality, emotional impact, storytelling)
- No creative selection from multiple treatments
- Current: One hardcoded template, one Gemini attempt (which failed)

### Missing: Visual Development
- No `VisualDeveloper` or `ConceptArtist` role
- Imagen is only invoked when brief has ZERO images
- No shot-specific keyframe generation with narrative progression
- No visual consistency enforcement across shots

### Missing: Commercial Quality Evaluation
- VideoCritic evaluates technical quality (flicker, anatomy) but not commercial viability
- No `CommercialCritic` role for:
  - Brand accuracy
  - Visual repetition
  - Narrative coherence
  - Emotional impact
  - Commercial appeal
  - Target audience fit

### Missing: Deterministic Brand Rendering
- End card uses whatever assets are provided (no brand-safe fallback)
- No text→image rendering of company names, URLs, taglines
- Typography is generic (PIL default fonts)

---

## Technical Debt

### 1. Exception Handling Too Broad
```python
except Exception as exc:
    log.warning("Gemini storyboard fallback: %s", type(exc).__name__)
```
- Should log full traceback
- Should distinguish retryable errors (timeout, rate limit) from fatal errors (schema mismatch)
- Should NOT silently degrade to offline fallback

### 2. Budget Enforcement Flawed
- Uses clip count ceiling instead of dollar ceiling
- `MAX_VEO_CLIPS=8` hardcoded, not dynamically calculated from remaining budget
- Correction loop can't use remaining $18 budget

### 3. Asset Reuse Logic
- Storyboard can assign same `asset_index` to multiple shots
- No diversity enforcement
- No check if assets are generic placeholders vs. real brand assets

### 4. Offline Fallback Is Not "Fallback"
- Offline plan is a hardcoded template, not a simplified version of Gemini plan
- It's a complete creative bypass
- Should be used only for unit tests, not production

### 5. Intelligence Layer Not Integrated
- BrandAnalyst runs but only provides audience context to Gemini
- TreatmentWriter, ImageCritic, VideoCritic exist in cinematic/ but not fully wired in promo/
- No ConceptDesigner, VisualDeveloper, CommercialCritic roles

---

## Why This Happened

### Design Assumption: User Provides Real Assets
The promo pipeline was designed assuming users provide:
- Real company logo
- Real product photography
- Real video footage

When these are placeholder/generic files, the pipeline has no way to know and proceeds as if they're real.

### Storyboard as Animation Director, Not Creative Director
The Gemini storyboard is prompted to:
- Choose asset indices (1-4)
- Choose camera motion (push_in, pan_left)
- Choose edit techniques (speed_ramp, match_cut)

It is NOT prompted to:
- Create a narrative concept
- Design unique scenes
- Generate visual descriptions for Imagen
- Evaluate creative originality

### QA as Technical QA, Not Commercial QA
VideoCritic checks:
- Is the footage stable? (flicker_warping)
- Are there anatomical defects? (anatomy_artifacts)
- Is it safe for all audiences? (brand_safety)

It does NOT check:
- Is this the right brand?
- Is this visually compelling?
- Does this tell a story?
- Would this work as a real ad?

---

## Impact Assessment

| Failure | Severity | Commerciality Impact | Technical Impact |
|---------|----------|---------------------|------------------|
| Wrong logo | **CRITICAL** | Unusable | None (renders correctly) |
| Visual repetition | **HIGH** | Boring, unprofessional | None (valid video) |
| No creative concept | **HIGH** | Generic, unmemorable | None (valid storyboard) |
| Gemini failure | **MEDIUM** | Lost AI creativity | Fallback worked |
| QA missed defects | **HIGH** | False approval | None (QA ran) |
| Generic text | **MEDIUM** | Amateur look | None (readable text) |
| Irrelevant effects | **MEDIUM** | Disconnected visuals | None (Veo generated correctly) |
| Budget ceiling | **LOW** | Slight quality loss | Fallback worked |

**Commercial Grade:** F (not deployable)  
**Technical Grade:** B (pipeline executed, no crashes, outputs generated)

**Gap:** Technical systems work, creative systems don't exist or failed.

---

## Recommendations

### Immediate Fixes (Block production use)

1. **Brand Validation Layer**
   - Create `BrandIdentityValidator` class
   - Verify logo matches company name (OCR or hash check)
   - Block production if assets are placeholder files
   - Enforce URL, tagline, company name consistency

2. **Fix Gemini Storyboard Exception**
   - Log full traceback
   - Add retry logic with exponential backoff
   - Validate response before parsing
   - NEVER silently fall back to offline plan in production mode

3. **Imagen Integration for Promo**
   - Generate unique keyframes even when brief has images
   - Use brief images as style reference, not as final shots
   - Create shot-specific visual prompts with narrative progression

4. **Commercial Quality Gate**
   - Add `CommercialCritic` role
   - Evaluate: brand accuracy, visual diversity, narrative coherence, commercial appeal
   - Hard-reject if wrong brand detected
   - Hard-reject if visual repetition > 50%

5. **Budget Ceiling Fix**
   - Use dollar budget for ceiling, not clip count
   - Dynamically calculate `max_veo_clips` from remaining budget
   - Allow correction loop to use ALL remaining budget

### Strategic Improvements (Enable autonomous studio)

6. **Creative Director Role**
   - Generate 3+ distinct commercial concepts
   - Evaluate each for: originality, audience fit, emotional impact, storytelling potential, production feasibility
   - Select strongest concept autonomously
   - Pass concept to Storyboard as creative constraint

7. **Visual Development Role**
   - Create shot-specific visual prompts for Imagen
   - Enforce visual consistency (lighting, color palette, style)
   - Ensure narrative progression (visual storytelling, not just motion variety)
   - Reject visually monotonous storyboards

8. **Art-Directed Typography**
   - Replace PIL text rendering with brand-aware text compositor
   - Use brand fonts, colors, layouts
   - Animated text (not static caption boxes)

9. **Storyboard Intelligence**
   - Each shot must have distinct: subject, composition, lighting design, emotional objective
   - Reject storyboards with repeated `asset_index` on adjacent shots
   - Reject storyboards with identical visual prompts

10. **Generalization**
    - Remove hardcoded templates (offline_plan should be emergency fallback only)
    - All creative decisions via AI roles (Creative Director → Visual Developer → Storyboard → Critics)
    - Works for ANY business/product/industry

---

## Implementation Priority

**Phase 1: Brand Safety (Block Wrong Logo)**
- BrandIdentityValidator
- Asset→company verification
- Production mode: block placeholder assets

**Phase 2: Creative Intelligence (Enable Real Concepts)**
- CreativeDirector role (generate 3 concepts, select best)
- VisualDeveloper role (shot-specific Imagen prompts)
- CommercialCritic role (brand accuracy, visual diversity, narrative coherence)

**Phase 3: Quality Improvement (Polish)**
- Fix Gemini storyboard exception handling
- Fix budget ceiling (dollar-based, not clip-based)
- Art-directed typography
- Storyboard diversity enforcement

**Phase 4: Generalization (Remove Hardcoding)**
- Remove offline_plan template
- All creative via AI roles
- Works for arbitrary briefs

---

## Test Plan

### Unit Tests (No API Calls)
- BrandIdentityValidator detects placeholder assets
- BrandIdentityValidator detects logo mismatch
- CommercialCritic detects visual repetition > 50%
- Budget ceiling respects dollar limit, not clip count

### Integration Tests (Mocked APIs)
- CreativeDirector generates 3 concepts, selects best
- VisualDeveloper creates 8 unique shot prompts
- Storyboard has no repeated asset_index on adjacent shots
- Pipeline blocks if BrandIdentityValidator fails

### Live Tests (Real APIs, $5 budget)
- Run LamLab brief with REAL logo, REAL product screenshots
- Verify: correct logo in end card, 8 unique keyframes, distinct visual narrative
- Verify: CommercialCritic approves or provides actionable rejection reason

---

## Success Criteria (Revised)

A commercial is COMMERCIALLY ACCEPTABLE when:

1. **Brand Integrity:** Correct logo, company name, URL, tagline rendered
2. **Visual Storytelling:** 8 unique shots with narrative progression (not just motion variety)
3. **Creative Originality:** Distinct concept (not generic template)
4. **Quality Control:** No critical defects (brand errors, visual repetition, frozen footage)
5. **Commercial Appeal:** Looks like a real ad, not a slideshow

**Current Status:** 0/5 criteria met  
**After Phase 1:** 1/5 (brand integrity)  
**After Phase 2:** 4/5 (brand, storytelling, originality, quality)  
**After Phase 3:** 5/5 (brand, storytelling, originality, quality, appeal)

---

**Next Step:** Implement Phase 1 (Brand Safety) and Phase 2 (Creative Intelligence) before attempting another live generation.
