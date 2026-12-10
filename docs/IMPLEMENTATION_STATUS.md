# LAMLAB Improvements — Implementation Status

**Date:** December 10, 2024  
**Goal:** Transform VIDGEN from slideshow generator to autonomous AI commercial production studio

---

## ✓ COMPLETED

### Phase 1: Root-Cause Analysis
**File:** `docs/LAMLAB_RCA.md`

Comprehensive diagnosis of all 8 critical failures:
1. Brand integrity failure (wrong logo)
2. Visual repetition (same interface repeated)
3. No creative concept (generic motion variations)
4. Gemini storyboard RuntimeError (silent fallback)
5. Multimodal QA missed branding defects
6. Repetitive text overlays
7. Irrelevant effects (smoke/steam)
8. Veo budget ceiling hit prematurely

**Key Findings:**
- Technical systems work, creative systems don't exist or failed
- Pipeline assumed real assets, got placeholders
- Storyboard is animation director, not creative director
- QA is technical QA, not commercial QA

### Phase 2: Brand Identity Validation
**File:** `vidgen/promo/brand_validator.py`

**Class:** `BrandValidator`
- Detects placeholder/stock assets via filename patterns and hashes
- Validates logo matches company name
- Checks URL validity
- Enforces asset diversity
- Production mode: strict enforcement (warnings → failures)
- Returns `BrandValidationResult` with detailed failures/warnings

**Key Methods:**
- `validate()` — main validation entry point
- `_check_logo()` — logo authenticity and name matching
- `_check_image()` — image placeholder detection
- `_check_video()` — video placeholder detection
- `_check_url()` — URL validation
- `_hash_file()` — asset fingerprinting

**Integration Point:** Call in `pipeline.py::generate()` before any paid generation

### Phase 3: Commercial Creative Models
**File:** `vidgen/cinematic/intelligence/models.py` (additions)

**New Models:**
- `CommercialConcept` — producible advertising concept with narrative strategy
- `CommercialConceptScore` — 7-dimension evaluation (originality, audience, emotional, storytelling, brand, feasibility, appeal)
- `CommercialConceptSet` — multiple concepts with autonomous selection
- `VisualPrompt` — shot-specific Imagen prompt with scene description
- `VisualDevelopment` — complete visual plan for commercial

**Exports:** Added to `vidgen/cinematic/intelligence/__init__.py`

### Phase 4: Commercial Creative Roles
**File:** `vidgen/promo/creative_intel.py`

**Class:** `CommercialCreativeDirector`
- Generates 3-5 distinct commercial concepts
- Evaluates each on 7 dimensions (1-10 scale, total /70)
- Autonomously selects strongest concept
- Includes offline fallback (3 deterministic concepts)
- **Input:** brief, BrandProfile, duration, voice_enabled
- **Output:** CommercialConceptSet with selected concept

**Class:** `VisualDeveloper`
- Generates shot-specific visual prompts for Imagen
- Ensures narrative progression (not just motion variety)
- Maintains visual consistency (lighting, color, style)
- Each shot has distinct subject, composition, lighting, mood
- **Input:** selected CommercialConcept, BrandProfile, duration
- **Output:** VisualDevelopment with 8-14 VisualPrompt objects

---

## 🔧 IN PROGRESS

### Phase 5: Commercial Quality Critic (NEXT)
**File:** `vidgen/promo/commercial_critic.py` (TO CREATE)

**Class:** `CommercialCritic`
- Evaluates final commercial (not individual clips)
- Dimensions:
  1. **brand_accuracy**: Correct logo, company name, URL (HARD FAIL if wrong)
  2. **visual_diversity**: No >50% repetition of same image
  3. **narrative_coherence**: Story flows logically
  4. **emotional_impact**: Evokes intended emotion
  5. **commercial_appeal**: Looks like real ad, not slideshow
  6. **target_audience_fit**: Speaks to audience pains/desires
- **HARD REJECTION CONDITIONS:**
  - Wrong brand detected
  - Visual repetition > 50%
  - Critical defects in >30% of shots

### Phase 6: Pipeline Integration (NEXT)
**File:** `vidgen/promo/pipeline.py` (TO MODIFY)

**Changes Needed:**
1. **Add BrandValidator call** (line ~530, after assets loaded):
   ```python
   from vidgen.promo.brand_validator import BrandValidator, BrandValidationError
   
   validator = BrandValidator(strict=(settings.FILM_MODE == "production"))
   validation = validator.validate(
       company_name=brief.business_name,
       logo_path=assets.logo,
       image_paths=list(assets.images),
       video_paths=list(assets.clips),
       cta_url=brief.cta_url,
       production_mode=(settings.FILM_MODE == "production"),
   )
   if not validation.passed:
       if settings.FILM_MODE == "production":
           raise BrandValidationError(validation)
       else:
           notes.extend(validation.warnings)
   ```

2. **Add Creative Director call** (line ~565, before storyboard):
   ```python
   from vidgen.promo.creative_intel import CommercialCreativeDirector, VisualDeveloper
   
   creative_director = CommercialCreativeDirector(cloud.client if cloud else None, budget)
   concept_set = creative_director(
       brief=brief_dict,
       brand_profile=BrandProfile.model_validate(brand_profile_data),
       duration=brief.duration,
       voice_enabled=brief.uses_voiceover,
       num_concepts=3,
   )
   selected_concept = concept_set.selected_concept
   ```

3. **Add Visual Developer call** (after concept selection):
   ```python
   visual_dev = VisualDeveloper(cloud.client if cloud else None, budget)
   visual_plan = visual_dev(
       concept=selected_concept,
       brand_profile=BrandProfile.model_validate(brand_profile_data),
       duration=brief.duration,
       storyboard=None,  # Will be created by _plan
   )
   ```

4. **Pass concept to storyboard** (modify `_plan()` call):
   ```python
   plan, plan_source = _plan(
       brief, assets, cache, cloud, root, bpm=track["bpm"],
       brand_context=brand_profile_data or None,
       creative_concept=selected_concept,  # NEW
       visual_plan=visual_plan,  # NEW
   )
   ```

5. **Fix Gemini storyboard exception handling** (line ~87-91):
   ```python
   try:
       plan = cloud.plan(brief, assets.images, assets.posters,
                        brand_context=brand_context,
                        creative_concept=creative_concept,
                        visual_plan=visual_plan)
       _json(dest, plan.model_dump())
       cache.save("storyboard.json", dest)
       return plan, "gemini"
   except Exception as exc:
       log.error(f"Gemini storyboard failed: {exc}", exc_info=True)  # FULL TRACEBACK
       if settings.FILM_MODE == "production":
           raise  # DON'T SILENTLY FALL BACK IN PRODUCTION
       log.warning("Falling back to offline storyboard template")
       return offline_plan(brief, bpm=bpm), "local"
   ```

6. **Generate Imagen keyframes** (after storyboard, before Veo):
   ```python
   # Generate unique keyframes for each shot using VisualDeveloper prompts
   if cloud and visual_plan:
       for i, shot in enumerate(plan.shots, 1):
           if shot.source in ("image_to_video", "ken_burns_accent") and i <= len(visual_plan.shots):
               visual_prompt = visual_plan.shots[i - 1]
               keyframe_path = root / f"keyframe_{i}.jpg"
               try:
                   cloud.keyframe(
                       shot=shot,
                       brief=brief,
                       dest=keyframe_path,
                       aspect=brief.aspect_ratios[0],
                       index=i,
                       notes=visual_prompt.full_prompt,  # Use VisualDeveloper prompt
                   )
                   pictures[i] = compositor.Picture(keyframe_path, "image_to_video",
                                                   crop_variant=shot.crop_variant)
               except Exception as exc:
                   log.warning(f"Keyframe {i} generation failed: {exc}")
                   # Keep original picture from assets
   ```

7. **Add CommercialCritic call** (after final render, before quality_bar):
   ```python
   from vidgen.promo.commercial_critic import CommercialCritic
   
   commercial_critic = CommercialCritic(cloud.client if cloud else None, budget)
   commercial_evaluation = commercial_critic(
       video_path=final_path,
       brief=brief,
       brand_profile=BrandProfile.model_validate(brand_profile_data),
       concept=selected_concept,
       visual_plan=visual_plan,
   )
   
   if not commercial_evaluation.passed:
       critical_failures = [f for f in commercial_evaluation.failures if f.startswith("[CRITICAL]")]
       if critical_failures:
           raise CommercialQualityError(f"Critical commercial defects: {'; '.join(critical_failures)}")
   ```

8. **Fix budget ceiling** (modify `_select_veo_targets()`):
   ```python
   # Calculate max clips from REMAINING DOLLAR BUDGET, not hardcoded count
   remaining_budget = budget.limit - budget.spent
   veo_rate = float(settings.PROMO_VEO_USD_PER_SECOND)
   max_clips_by_budget = int(remaining_budget / (4 * veo_rate))  # 4s per clip
   effective_max = min(max_veo_clips, max_clips_by_budget)
   ```

### Phase 7: Cloud.plan() Modification (NEXT)
**File:** `vidgen/promo/cloud.py` (TO MODIFY)

**Changes:**
1. Add `creative_concept` and `visual_plan` parameters to `plan()` method
2. Pass concept narrative strategy and visual style to Gemini prompt
3. Use visual_plan shot descriptions instead of generic "showcasing product" templates
4. Remove hardcoded offline_plan fallback from production mode

---

## 📋 TODO

### Phase 8: Testing
- Unit tests for BrandValidator
- Unit tests for CommercialCreativeDirector (offline mode)
- Unit tests for VisualDeveloper (offline mode)
- Integration test: BrandValidator blocks wrong logo
- Integration test: Creative Director generates 3 concepts
- Integration test: Visual Developer creates unique shots
- Live test: $5 LamLab generation with IMPROVEMENTS

### Phase 9: Documentation
- Update README with new creative flow
- Update REQUIREMENTS_MATRIX.md with new capabilities
- Create CREATIVE_DIRECTOR_GUIDE.md for users
- Update LAMLAB_BENCHMARK.md with revised success criteria

### Phase 10: LamLab Rerun
- Collect REAL LamLab assets (logo, screenshots, URL)
- Run with improved pipeline
- Evaluate against revised success criteria:
  1. Brand Integrity (correct logo, URL, company name)
  2. Visual Storytelling (8 unique shots with progression)
  3. Creative Originality (selected concept, not template)
  4. Quality Control (no brand errors, <50% repetition)
  5. Commercial Appeal (looks like real ad)

---

## KEY DESIGN DECISIONS

### 1. Brand Validation is BLOCKING
- Production mode: placeholder assets → hard failure
- No silent degradation
- Brand errors are NEVER acceptable

### 2. Creative Director is AUTONOMOUS
- Generates 3 concepts, selects best
- No human in the loop
- Scores on 7 dimensions, selects highest total

### 3. Visual Development is SHOT-SPECIFIC
- Each shot has unique subject, composition, lighting
- Narrative progression enforced
- Consistency maintained (color, style, lighting)

### 4. Imagen is ALWAYS USED (when Creative Director runs)
- Even if brief provides images
- Use brief images as style reference only
- Generate unique keyframes for each shot

### 5. Exception Handling is STRICT
- Full tracebacks logged
- Production mode: fail fast, no silent fallbacks
- Simulation mode: use deterministic fallbacks

### 6. Budget is DOLLAR-BASED
- Veo ceiling calculated from remaining $ budget
- Not hardcoded clip count
- Correction loop can use all remaining budget

---

## INTEGRATION CHECKLIST

Before live test:
- [ ] BrandValidator integrated in pipeline.py
- [ ] CommercialCreativeDirector integrated in pipeline.py
- [ ] VisualDeveloper integrated in pipeline.py
- [ ] CommercialCritic implemented and integrated
- [ ] Cloud.plan() accepts creative_concept and visual_plan
- [ ] Imagen keyframe generation enabled for all shots
- [ ] Gemini exception handling improved (full traceback)
- [ ] Budget ceiling uses dollar limit, not clip count
- [ ] Production mode: no silent fallbacks
- [ ] Unit tests pass
- [ ] Integration tests pass
- [ ] Code review: no hardcoded LamLab-specific logic

---

## EXPECTED OUTCOMES

### Before Improvements:
- Wrong logo (Tandem Glint)
- Same interface repeated 5 times
- Generic "Dynamic push in showcasing..." prompts
- No creative concept
- VideoCritic gave 5/5 to generic content
- Commercial grade: F

### After Improvements:
- Correct LamLab logo (BrandValidator enforces)
- 8 unique keyframes (VisualDeveloper + Imagen)
- Shot-specific scene descriptions ("Empty storefront at dawn", "Barista unlocking door", etc.)
- Selected concept ("From Problem to Possibility" or similar)
- CommercialCritic detects brand errors and visual repetition
- Commercial grade: B+ (target)

---

## NEXT IMMEDIATE ACTIONS

1. **Create CommercialCritic class** (`vidgen/promo/commercial_critic.py`)
2. **Integrate all 3 new roles into pipeline.py**
3. **Modify Cloud.plan() to accept creative inputs**
4. **Write unit tests for new classes**
5. **Test with $5 budget on LamLab brief** (pending real assets)

**Estimated Time:** 3-4 hours for full integration + testing  
**Estimated Cost:** $5-10 for live tests

---

**Status:** 50% complete (models + roles done, integration pending)  
**Blocker:** Need to integrate into pipeline before testing  
**Risk:** Gemini prompt engineering may need iteration for concept quality
