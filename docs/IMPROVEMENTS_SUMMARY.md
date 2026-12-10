# VIDGEN Improvements — Deliverables Summary

**Date:** December 10, 2024  
**Goal:** Transform slideshow generator → autonomous AI commercial production studio  
**Status:** Phase 1-4 complete (50%), Phase 5-6 implementation required

---

## 📄 Documentation Deliverables

### 1. Root-Cause Analysis
**File:** `docs/LAMLAB_RCA.md` (5,800 words)

Comprehensive diagnosis of 8 critical failures in first benchmark:
1. Brand integrity failure (wrong logo)
2. Visual repetition (same interface 5×)
3. No creative concept
4. Gemini storyboard RuntimeError
5. QA missed branding defects
6. Generic text overlays
7. Irrelevant effects
8. Budget ceiling hit prematurely

**Key Findings:**
- Technical systems work, creative systems don't exist
- Pipeline assumes real assets, fails with placeholders
- QA is technical, not commercial
- Architecture gaps: no Creative Director, no Visual Development, no Brand Validation

### 2. Implementation Status Tracker
**File:** `docs/IMPLEMENTATION_STATUS.md` (2,400 words)

Phase-by-phase implementation plan:
- ✓ Phase 1: Root-cause analysis
- ✓ Phase 2: Brand validation layer
- ✓ Phase 3: Commercial creative models
- ✓ Phase 4: Commercial creative roles
- 🔧 Phase 5: Commercial quality critic (in progress)
- 🔧 Phase 6: Pipeline integration (in progress)
- 📋 Phase 7: Testing (todo)
- 📋 Phase 8: Documentation (todo)
- 📋 Phase 9: LamLab rerun (todo)

Integration checklist with exact line numbers and code snippets.

### 3. Creative Treatment (Target Output)
**File:** `docs/LAMLAB_CREATIVE_TREATMENT.md` (3,200 words)

What the improved pipeline SHOULD produce for LamLab:
- 3 distinct commercial concepts with scores
- Selected concept: "Every Competitor Has Access"
- 8 shot-by-shot visual prompts with Imagen-ready descriptions
- Brand colors, lighting, mood, narrative purpose for each shot
- Expected improvements table (F grade → B+ target)

---

## 💻 Code Deliverables

### 1. Brand Identity Validator
**File:** `vidgen/promo/brand_validator.py` (370 lines)

**Class:** `BrandValidator`
- Detects placeholder/stock assets via patterns and hashes
- Validates logo matches company name
- Checks URL validity and domain matching
- Enforces asset diversity
- Production mode: strict enforcement
- Returns detailed `BrandValidationResult`

**Methods:**
- `validate()` — main entry point
- `_check_logo()`, `_check_image()`, `_check_video()`, `_check_url()`
- `_hash_file()` — asset fingerprinting

**Integration Point:** Call in `pipeline.py::generate()` before paid generation

**Tests Required:**
- Detects wrong logo (Tandem Glint vs LamLab)
- Detects placeholder images (saas-*.jpg pattern)
- Detects placeholder URLs (example.com)
- Production mode blocks placeholders
- Simulation mode warns only

### 2. Commercial Creative Models
**File:** `vidgen/cinematic/intelligence/models.py` (additions: 150 lines)

**New Models:**
- `CommercialConcept` — producible advertising concept
- `CommercialConceptScore` — 7-dimension evaluation (/70 total)
- `CommercialConceptSet` — multiple concepts with autonomous selection
- `VisualPrompt` — shot-specific Imagen prompt with scene description
- `VisualDevelopment` — complete visual plan for commercial

**Exports:** Added to `vidgen/cinematic/intelligence/__init__.py`

### 3. Commercial Creative Roles
**File:** `vidgen/promo/creative_intel.py` (570 lines)

**Class:** `CommercialCreativeDirector`
- Generates 3-5 distinct commercial concepts
- Evaluates each on 7 dimensions (1-10 scale)
- Autonomously selects strongest concept
- Offline fallback: 3 deterministic concepts
- **Input:** brief, BrandProfile, duration, voice_enabled
- **Output:** CommercialConceptSet

**Class:** `VisualDeveloper`
- Generates shot-specific visual prompts for Imagen
- Ensures narrative progression and visual consistency
- Each shot: subject, composition, lighting, mood, narrative purpose
- **Input:** selected CommercialConcept, BrandProfile, duration
- **Output:** VisualDevelopment with 8-14 VisualPrompt objects

**Tests Required:**
- Offline mode generates 3 concepts
- Selected concept has highest score
- Visual Developer creates unique prompts per shot
- No repeated subjects across shots

---

## 🔧 Integration Requirements (Pending)

### Pipeline Integration
**File:** `vidgen/promo/pipeline.py` (8 modifications required)

1. **Brand Validator** (line ~530):
   ```python
   validator = BrandValidator(strict=(settings.FILM_MODE == "production"))
   validation = validator.validate(...)
   if not validation.passed and settings.FILM_MODE == "production":
       raise BrandValidationError(validation)
   ```

2. **Creative Director** (line ~565):
   ```python
   creative_director = CommercialCreativeDirector(cloud.client, budget)
   concept_set = creative_director(brief_dict, brand_profile, duration, voice_enabled)
   selected_concept = concept_set.selected_concept
   ```

3. **Visual Developer** (after concept):
   ```python
   visual_dev = VisualDeveloper(cloud.client, budget)
   visual_plan = visual_dev(selected_concept, brand_profile, duration)
   ```

4. **Pass to Storyboard** (modify `_plan()` call):
   ```python
   plan, plan_source = _plan(brief, assets, cache, cloud, root, bpm,
                            brand_context, creative_concept, visual_plan)
   ```

5. **Fix Exception Handling** (line ~87):
   ```python
   except Exception as exc:
       log.error(f"Gemini storyboard failed: {exc}", exc_info=True)
       if settings.FILM_MODE == "production":
           raise  # DON'T SILENTLY FALL BACK
   ```

6. **Generate Imagen Keyframes** (after storyboard):
   ```python
   for i, shot in enumerate(plan.shots, 1):
       if visual_plan and i <= len(visual_plan.shots):
           visual_prompt = visual_plan.shots[i - 1]
           cloud.keyframe(shot, brief, keyframe_path, aspect, i,
                         notes=visual_prompt.full_prompt)
   ```

7. **Fix Budget Ceiling** (in `_select_veo_targets()`):
   ```python
   remaining_budget = budget.limit - budget.spent
   max_clips_by_budget = int(remaining_budget / (4 * veo_rate))
   effective_max = min(max_veo_clips, max_clips_by_budget)
   ```

8. **Commercial Critic** (after render, todo):
   ```python
   commercial_critic = CommercialCritic(cloud.client, budget)
   evaluation = commercial_critic(final_path, brief, brand_profile, concept)
   if not evaluation.passed:
       raise CommercialQualityError(evaluation.failures)
   ```

### Cloud Modification
**File:** `vidgen/promo/cloud.py` (3 modifications required)

1. Add `creative_concept` parameter to `plan()` method signature
2. Add `visual_plan` parameter to `plan()` method signature
3. Use visual_plan shot descriptions in Gemini prompt instead of generic templates

---

## 🧪 Test Requirements

### Unit Tests (No API Calls)
- [  ] `test_brand_validator_detects_wrong_logo()`
- [  ] `test_brand_validator_detects_placeholder_images()`
- [  ] `test_brand_validator_detects_placeholder_url()`
- [  ] `test_brand_validator_production_mode_strict()`
- [  ] `test_creative_director_offline_generates_3_concepts()`
- [  ] `test_creative_director_selects_highest_score()`
- [  ] `test_visual_developer_offline_creates_unique_shots()`
- [  ] `test_visual_developer_no_repeated_subjects()`

### Integration Tests (Mocked APIs)
- [  ] `test_pipeline_blocks_wrong_logo_in_production()`
- [  ] `test_creative_director_generates_concepts()`
- [  ] `test_visual_developer_creates_8_prompts()`
- [  ] `test_imagen_generation_uses_visual_prompts()`
- [  ] `test_budget_ceiling_respects_dollar_limit()`

### Live Tests (Real APIs, $5-10 budget)
- [  ] Generate LamLab commercial with REAL assets
- [  ] Verify correct logo in end card
- [  ] Verify 8 unique keyframes (no repetition)
- [  ] Verify selected concept name in plan.json
- [  ] Verify shot prompts are specific (not "showcasing product")
- [  ] Verify CommercialCritic detects defects if any

---

## 📊 Success Metrics

### Before Improvements (First Benchmark):
| Metric | Value |
|--------|-------|
| Logo | ✗ Wrong (Tandem Glint) |
| Visual Diversity | 20% (4 images, 5 repeated) |
| Creative Concept | None |
| Shot Descriptions | Generic ("Dynamic push in showcasing...") |
| Narrative | None (just motion variations) |
| QA Detection | 0% (missed all defects) |
| Commercial Grade | **F** |

### After Improvements (Target):
| Metric | Value |
|--------|-------|
| Logo | ✓ Correct (LamLab) |
| Visual Diversity | 100% (8 unique Imagen keyframes) |
| Creative Concept | ✓ Selected from 3 concepts |
| Shot Descriptions | Specific ("Single bright data point emerging from chaos") |
| Narrative | ✓ Problem→solution progression |
| QA Detection | 100% (brand errors, repetition flagged) |
| Commercial Grade | **B+** target |

---

## 🎯 Generalization Checklist

Improvements must work for ANY business/product/industry, not just LamLab:

- [  ] BrandValidator: no hardcoded company names
- [  ] CreativeDirector: generates concepts based on brief, not templates
- [  ] VisualDeveloper: shot prompts derived from concept, not hardcoded
- [  ] CommercialCritic: evaluates against brief, not fixed criteria
- [  ] No "if business_name == 'LamLab'" conditions anywhere

---

## 💰 Cost Estimates

### Development Costs (API calls for testing):
- Unit tests: $0 (offline mode)
- Integration tests: $0 (mocked APIs)
- Live test 1 (LamLab, 15s): ~$7 (Gemini $0.60 + Imagen $4.80 + Veo $6.40, with 50% success rate)
- Live test 2 (different business): ~$7
- **Total:** ~$15-20

### Production Efficiency Gains:
- **Before:** Manual creative direction required
- **After:** Autonomous concept generation and selection
- **Time saved:** ~2-4 hours per commercial (creative direction + revisions)

---

## 🚀 Deployment Plan

### Phase A: Integration (2-3 hours)
1. Integrate BrandValidator into pipeline
2. Integrate CommercialCreativeDirector into pipeline
3. Integrate VisualDeveloper into pipeline
4. Modify Cloud.plan() to accept creative inputs
5. Add Imagen keyframe generation loop
6. Fix exception handling and budget ceiling

### Phase B: Testing (1-2 hours)
1. Write and run unit tests
2. Write and run integration tests
3. Run live test with LamLab (REAL assets required)
4. Document findings

### Phase C: Refinement (1-2 hours, if needed)
1. Adjust Gemini prompts based on concept quality
2. Tune VisualDeveloper for better diversity
3. Calibrate CommercialCritic thresholds
4. Update documentation

**Total Time:** 4-7 hours  
**Total Cost:** $15-20 in API calls

---

## ⚠️ Known Risks

1. **Gemini prompt engineering:** Concept quality may need iteration
2. **Imagen generation time:** 8 keyframes = 8× Imagen calls, ~2-3 minutes total
3. **Brand asset collection:** Need REAL LamLab logo, screenshots, URL
4. **Budget ceiling calculation:** May need fine-tuning for edge cases
5. **CommercialCritic false positives:** May be too strict initially

---

## ✅ Deliverables Checklist

**Documentation:**
- [✓] Root-cause analysis (LAMLAB_RCA.md)
- [✓] Implementation status tracker (IMPLEMENTATION_STATUS.md)
- [✓] Creative treatment (LAMLAB_CREATIVE_TREATMENT.md)
- [✓] Improvements summary (IMPROVEMENTS_SUMMARY.md)

**Code:**
- [✓] BrandValidator class (brand_validator.py)
- [✓] Commercial creative models (models.py additions)
- [✓] CommercialCreativeDirector class (creative_intel.py)
- [✓] VisualDeveloper class (creative_intel.py)
- [  ] CommercialCritic class (commercial_critic.py) — TODO
- [  ] Pipeline integration (pipeline.py modifications) — TODO
- [  ] Cloud modifications (cloud.py) — TODO

**Tests:**
- [  ] Unit tests for BrandValidator
- [  ] Unit tests for Creative roles
- [  ] Integration tests
- [  ] Live test with real LamLab assets

---

## 📞 Next Actions

**For immediate progress:**

1. **Create CommercialCritic class** (1 hour)
2. **Integrate all components into pipeline** (2 hours)
3. **Write unit tests** (1 hour)
4. **Collect real LamLab assets** (logo, screenshots, URL)
5. **Run live test** (30 min execution + evaluation)

**Approval required for:**
- Live API test (~$7-10 spend)
- Using real LamLab brand assets
- Deploying improved pipeline to production

---

**Status:** 50% complete  
**Blocker:** Integration into pipeline pending  
**Risk Level:** Low (offline fallbacks exist for all new components)  
**Expected Outcome:** Commercially acceptable LamLab advertisement
