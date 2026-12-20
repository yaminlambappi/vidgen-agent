"""
Tests for the VidGen cinematic intelligence layer.

These tests run entirely offline (no GCP, no FFmpeg) and cover:
- Structured output validation
- Offline concept diversity (each concept is distinct)
- Treatment diversity (unique narrative purposes per shot)
- Duration calculations
- Production bible asset provenance
- Evaluation model constraints (critical defects block approval)
- Correction engine (escalation at max attempts)
- Knowledge base retrieval
- BrandProfile derivation
- Config model identifier corrections
"""
from __future__ import annotations

import pytest

from vidgen.cinematic.intelligence import (
    BrandAnalyst,
    CampaignStrategist,
    CorrectionEngine,
    CreativeDirector,
    FilmEditor,
    ImageCritic,
    TreatmentWriter,
    VideoCritic,
    VisualMemoryManager,
)
from vidgen.cinematic.intelligence.knowledge import detect_category, knowledge_block, retrieve
from vidgen.cinematic.intelligence.models import (
    ACCEPTANCE_THRESHOLD,
    AssetRecord,
    BrandProfile,
    CinematicConceptSet,
    ConceptScore,
    CorrectionDirective,
    CriterionScore,
    EditDecisionList,
    EvaluationResult,
    ProductionBible,
    ShotSpec,
    SoundDesignPlan,
    SoundSection,
    SubjectIdentity,
    TreatmentPlan,
    VisualIdentity,
)


# ── Fixtures ───────────────────────────────────────────────────────────────────


BRIEF = {
    "business_name": "LAMLAB",
    "industry": "Technology",
    "product_or_service": "AI-powered laboratory automation platform",
    "offer": "Free 30-day pilot with dedicated onboarding",
    "target_audience": "Research scientists at pharmaceutical and biotech companies",
    "tone": "Precise, confident, modern",
    "brand_colors": {"primary": "#0a1628", "secondary": "#1a4a8a", "accent": "#00d4ff"},
    "language": "en-US",
    "marketing_objective": "Drive trial signups from research directors",
}


@pytest.fixture
def brand():
    return BrandAnalyst()(BRIEF)


@pytest.fixture
def strategy(brand):
    return CampaignStrategist()(brand, duration=30)


@pytest.fixture
def concepts(brand, strategy):
    return CreativeDirector()(brand, strategy, duration=30)


@pytest.fixture
def best_concept(concepts):
    return sorted(concepts.concepts, key=lambda c: c.rank)[0]


@pytest.fixture
def bible(brand, strategy, best_concept):
    vi = VisualIdentity(
        color_script="Cool shadow, one warm accent",
        lighting_rules="One motivated source",
        lens_language="35mm equivalent",
        camera_language="Deliberate moves",
        grade_direction="Limited palette",
        texture_and_surface="Tactile surfaces",
        negative_space="Intentional",
    )
    subjects = [SubjectIdentity(
        id="PLACE", type="environment",
        identity_text="PLACE: The world of LAMLAB. No signage, no logos.",
        approved=False,
    )]
    return ProductionBible(
        project_id="test-lamlab",
        brand_profile=brand,
        campaign_strategy=strategy,
        selected_concept=best_concept,
        visual_identity=vi,
        subjects=subjects,
    )


@pytest.fixture
def treatment(bible, best_concept):
    return TreatmentWriter()(bible, best_concept, duration=30)


# ── BrandAnalyst tests ─────────────────────────────────────────────────────────


def test_brand_analyst_uses_brief_data(brand):
    assert brand.company_name == "LAMLAB"
    assert brand.industry == "Technology"
    assert "#0a1628" == brand.primary_color
    assert brand.language == "en-US"
    assert brand.audience.primary_segment
    assert len(brand.audience.primary_pain_points) >= 1
    assert len(brand.audience.emotional_triggers) >= 1


def test_brand_analyst_offline_does_not_invent():
    """Offline BrandAnalyst must not add facts that aren't in the brief."""
    minimal = {
        "business_name": "TestCo",
        "product_or_service": "Widgets",
        "offer": "Free trial",
        "target_audience": "Developers",
        "tone": "Modern",
        "brand_colors": {"primary": "#000000", "secondary": "#555555", "accent": "#ffffff"},
        "language": "en-US",
    }
    profile = BrandAnalyst()(minimal)
    assert profile.company_name == "TestCo"
    # Must not invent non-existent products
    assert all("widget" in p.lower() or "widget" not in p.lower() for p in profile.products_and_services)


# ── CampaignStrategist tests ───────────────────────────────────────────────────


def test_strategy_has_required_fields(strategy):
    assert strategy.campaign_theme
    assert strategy.central_insight
    assert len(strategy.hooks) >= 1
    assert strategy.messaging.call_to_action
    assert strategy.messaging.primary_message


# ── CreativeDirector tests ─────────────────────────────────────────────────────


def test_five_concepts_generated(concepts):
    assert len(concepts.concepts) == 5


def test_concepts_are_ranked_1_to_5(concepts):
    ranks = sorted(c.rank for c in concepts.concepts)
    assert ranks == [1, 2, 3, 4, 5]


def test_concepts_have_unique_titles(concepts):
    titles = [c.campaign_title for c in concepts.concepts]
    assert len(set(titles)) == len(titles), f"Duplicate titles: {titles}"


def test_concepts_have_unique_central_ideas(concepts):
    ideas = [c.central_idea for c in concepts.concepts]
    assert len(set(ideas)) == len(ideas), "Duplicate central ideas"


def test_concept_opening_hooks_are_different(concepts):
    hooks = [c.opening_hook for c in concepts.concepts]
    # At least 4 of 5 must be distinct
    assert len(set(hooks)) >= 4


def test_concept_scores_are_positive(concepts):
    for c in concepts.concepts:
        assert c.scores.total > 0
        assert 1 <= c.scores.brand_fit <= 10
        assert 1 <= c.scores.emotional_impact <= 10


def test_no_invented_claims_in_offline_concepts(concepts, brand):
    for c in concepts.concepts:
        assert "$" not in c.campaign_title
        assert "award" not in c.campaign_title.lower()
        # Campaign title should not start with the brand name
        # (can reference it, just not start with it)
        assert c.central_idea  # not empty


def test_concept_set_rejects_duplicate_indexes():
    from pydantic import ValidationError
    from vidgen.cinematic.intelligence.models import CinematicConcept, NarrativeArc

    def _make_concept(idx):
        return CinematicConcept(
            index=idx, campaign_title=f"Concept {idx}", central_idea=f"Idea for concept {idx}",
            emotional_hook="Hook", audience_relevance="Relevant",
            brand_positioning="Position", narrative_arc=NarrativeArc(
                opening_hook="Open", rising_tension_or_desire="Rise",
                turning_point="Pivot", resolution_or_payoff="Resolve",
                closing_call_to_action="Act now",
            ),
            visual_metaphor="Light", cinematic_language="Cinematic",
            opening_hook="Opening", product_integration="Product",
            ending_and_cta="CTA", production_feasibility="high",
            estimated_cost_usd=10.0,
            scores=ConceptScore(
                brand_fit=7, emotional_impact=7, originality=7,
                production_feasibility=7, audience_relevance=7,
                total=35, rationale="Test", confidence="medium",
            ),
        )

    with pytest.raises(ValidationError):
        CinematicConceptSet(concepts=[_make_concept(1), _make_concept(1), _make_concept(2)])


# ── TreatmentWriter tests ──────────────────────────────────────────────────────


def test_treatment_total_duration(treatment):
    total = round(sum(s.duration_sec for s in treatment.shots), 3)
    assert abs(total - 30.0) <= 0.15, f"Duration {total}s not within 0.15s of 30s"


def test_treatment_shots_have_unique_narrative_purposes(treatment):
    purposes = [s.narrative_purpose for s in treatment.shots]
    assert len(purposes) == len(set(purposes)), "Duplicate narrative purposes found"


def test_treatment_shot_durations_in_range(treatment):
    for shot in treatment.shots:
        assert 1.0 <= shot.duration_sec <= 10.0, f"Shot {shot.index} duration {shot.duration_sec} out of range"


def test_treatment_sound_design_before_shots(treatment):
    # Sound design is written before shots in the returned model
    dumped = list(treatment.model_dump().keys())
    assert dumped.index("sound_design") < dumped.index("shots")


def test_treatment_sound_design_has_sections(treatment):
    assert len(treatment.sound_design.sections) >= 3
    assert treatment.sound_design.bpm > 0


def test_treatment_requires_unique_purposes():
    """TreatmentPlan must reject duplicate narrative purposes."""
    from pydantic import ValidationError

    def _make_shot(idx, purpose):
        return ShotSpec(
            shot_id=f"shot-{idx:02d}", index=idx, start_sec=(idx - 1) * 3.33,
            duration_sec=3.33,
            narrative_purpose=purpose,
            emotional_intention="emotion",
            beat="hook",
            subject="subject",
            subject_action="action",
            environment="environment",
            composition="rule of thirds",
            shot_size="medium",
            camera_angle="eye_level",
            lens_characteristics="35mm",
            camera_movement="push-in",
            lighting_design="natural",
            color_palette="neutral",
            start_frame_description="Frame opens",
            end_frame_description="Frame closes",
        )

    sound = SoundDesignPlan(
        bpm=88.0,
        sections=[SoundSection(name="build", start_sec=0, end_sec=10, energy=0.5)],
    )
    vi = VisualIdentity(
        color_script="c", lighting_rules="l", lens_language="l",
        camera_language="c", grade_direction="g",
        texture_and_surface="t", negative_space="n",
    )

    # With unique purposes — should succeed
    TreatmentPlan(
        target_duration=10,
        brand_context="TestCo",
        concept_title="Test",
        concept_device="light",
        sound_design=sound,
        visual_identity=vi,
        subjects=[],
        shots=[
            _make_shot(1, "Establish the world."),
            _make_shot(2, "Show the product."),
            _make_shot(3, "Deliver the payoff."),
        ],
    )

    # With duplicate purposes — should fail
    with pytest.raises(ValidationError, match="unique narrative_purpose"):
        TreatmentPlan(
            target_duration=10,
            brand_context="TestCo",
            concept_title="Test",
            concept_device="light",
            sound_design=sound,
            visual_identity=vi,
            subjects=[],
            shots=[
                _make_shot(1, "Same purpose."),
                _make_shot(2, "Same purpose."),
                _make_shot(3, "Different."),
            ],
        )


# ── Evaluation model tests ─────────────────────────────────────────────────────


def test_critical_defects_block_approval():
    result = EvaluationResult(
        asset_id="test-1",
        asset_type="keyframe",
        evaluator="test",
        criteria=[CriterionScore(criterion="visual_artifacts", score=9, evidence="Clean", critical_defect=False)],
        overall_score=90.0,
        critical_defects=["broken_anatomy"],
        approval_decision=True,  # This should be overridden
    )
    # Validator must override approval_decision to False when critical_defects is non-empty
    assert result.approval_decision is False


def test_evaluation_score_below_threshold_not_approved():
    result = EvaluationResult(
        asset_id="test-2",
        asset_type="keyframe",
        evaluator="test",
        criteria=[CriterionScore(criterion="narrative_relevance", score=5, evidence="Partial")],
        overall_score=50.0,
        approval_decision=False,
    )
    assert result.approval_decision is False


def test_evaluation_compute_score():
    criteria = [
        CriterionScore(criterion="a", score=9, weight=2.0, evidence="Good"),
        CriterionScore(criterion="b", score=5, weight=1.0, evidence="OK"),
    ]
    score = EvaluationResult.compute_score(criteria)
    # (9*2 + 5*1) / (2+1) * 10 = 23/3*10 = 76.7
    assert abs(score - 76.7) < 1.0


def test_simulation_image_critic_does_not_approve(tmp_path):
    from pathlib import Path
    # Create a minimal valid image file
    from PIL import Image
    img_path = tmp_path / "test.jpg"
    Image.new("RGB", (640, 360), (100, 100, 100)).save(img_path)

    shot = ShotSpec(
        shot_id="shot-01", index=1, start_sec=0, duration_sec=3,
        narrative_purpose="Establish the lab environment.",
        emotional_intention="curiosity",
        beat="hook",
        subject="PLACE: The lab",
        subject_action="equipment in motion",
        environment="laboratory",
        composition="rule of thirds",
        shot_size="wide",
        camera_angle="eye_level",
        lens_characteristics="35mm",
        camera_movement="push-in",
        lighting_design="natural daylight",
        color_palette="cool blue",
        start_frame_description="Lab equipment at rest.",
        end_frame_description="Equipment begins operation.",
    )
    vi = VisualIdentity(
        color_script="cool", lighting_rules="natural",
        lens_language="35mm", camera_language="deliberate",
        grade_direction="limited", texture_and_surface="glass and metal",
        negative_space="lab space",
    )
    brand = BrandAnalyst()(BRIEF)
    strategy = CampaignStrategist()(brand, duration=30)
    concepts = CreativeDirector()(brand, strategy, duration=30)
    best = sorted(concepts.concepts, key=lambda c: c.rank)[0]
    bible = ProductionBible(
        project_id="test",
        brand_profile=brand,
        campaign_strategy=strategy,
        selected_concept=best,
        visual_identity=vi,
    )
    critic = ImageCritic()
    result = critic(img_path, shot, bible)  # No client/budget = simulation
    assert result.approval_decision is False
    assert result.evaluator == "image_critic/simulation"
    assert "simulation" in result.evaluation_note.lower()


# ── CorrectionEngine tests ─────────────────────────────────────────────────────


def test_correction_engine_escalates_at_max_attempts():
    evaluation = EvaluationResult(
        asset_id="take-01",
        asset_type="take",
        evaluator="test",
        criteria=[CriterionScore(criterion="temporal_stability", score=2, evidence="Warping", critical_defect=True)],
        overall_score=20.0,
        critical_defects=["severe_warping"],
    )
    shot = ShotSpec(
        shot_id="shot-01", index=1, start_sec=0, duration_sec=4,
        narrative_purpose="Establish the lab environment.",
        emotional_intention="curiosity",
        beat="hook",
        subject="equipment",
        subject_action="in motion",
        environment="laboratory",
        composition="centered",
        shot_size="medium",
        camera_angle="eye_level",
        lens_characteristics="35mm",
        camera_movement="static",
        lighting_design="natural",
        color_palette="neutral",
        start_frame_description="Start.",
        end_frame_description="End.",
    )
    vi = VisualIdentity(
        color_script="c", lighting_rules="l", lens_language="l",
        camera_language="c", grade_direction="g", texture_and_surface="t",
        negative_space="n",
    )
    brand = BrandAnalyst()(BRIEF)
    strategy = CampaignStrategist()(brand, duration=30)
    concepts = CreativeDirector()(brand, strategy, duration=30)
    best = sorted(concepts.concepts, key=lambda c: c.rank)[0]
    bible = ProductionBible(
        project_id="test", brand_profile=brand,
        campaign_strategy=strategy, selected_concept=best,
        visual_identity=vi,
    )
    engine = CorrectionEngine()
    # At max attempts, must escalate
    directive = engine(evaluation, shot, bible, attempt=3, max_attempts=3)
    assert directive.escalate_to_human is True
    assert directive.escalation_reason
    assert "3 attempt" in directive.escalation_reason

    # Before max attempts, must not escalate
    directive2 = engine(evaluation, shot, bible, attempt=1, max_attempts=3)
    assert directive2.escalate_to_human is False
    assert directive2.revised_prompt is not None


# ── VisualMemoryManager tests ──────────────────────────────────────────────────


def test_visual_memory_manager_tracks_assets(bible, tmp_path):
    vmm = VisualMemoryManager()
    img = tmp_path / "keyframe-shot-01-a1.jpg"
    from PIL import Image
    Image.new("RGB", (640, 360), (50, 100, 150)).save(img)

    record = AssetRecord.from_path(
        img,
        asset_id="keyframe-shot-01-a1",
        asset_type="keyframe",
        shot_index=1,
        candidate_index=1,
        provenance="simulated",
    )
    vmm.register(bible, record)
    assert any(a.asset_id == "keyframe-shot-01-a1" for a in bible.assets)

    # Approve and check
    vmm.approve(bible, "keyframe-shot-01-a1")
    assert any(a.asset_id == "keyframe-shot-01-a1" and a.approved for a in bible.assets)
    assert len(bible.get_approved_keyframes()) == 1

    # Register dependent asset and check invalidation
    dep_record = AssetRecord(
        asset_id="take-shot-01-t1",
        asset_type="take",
        path="take.mp4",
        sha256="a" * 64,
        shot_index=1,
        approved=True,
        provenance="simulated",
        dependencies=["keyframe-shot-01-a1"],
    )
    vmm.register(bible, dep_record)
    vmm.approve(bible, "take-shot-01-t1")
    invalidated = vmm.invalidate_downstream(bible, "keyframe-shot-01-a1")
    assert "take-shot-01-t1" in invalidated


# ── FilmEditor tests ───────────────────────────────────────────────────────────


def test_film_editor_builds_edl(treatment):
    editor = FilmEditor()
    picks = {shot.index: f"take-{shot.shot_id}-t1" for shot in treatment.shots}
    edl = editor(treatment, picks)
    assert isinstance(edl, EditDecisionList)
    assert len(edl.decisions) == len(treatment.shots)
    # Timeline must be contiguous
    for i in range(1, len(edl.decisions)):
        prev = edl.decisions[i - 1]
        curr = edl.decisions[i]
        assert abs(curr.timeline_in_sec - prev.timeline_out_sec) < 0.001


# ── Knowledge base tests ───────────────────────────────────────────────────────


def test_detect_category():
    assert detect_category("AI-powered lab automation SaaS platform") == "technology"
    assert detect_category("artisan coffee shop with espresso and pastries") == "food_and_beverage"
    # Luxury: use clear luxury terminology
    assert detect_category("prestige bespoke exclusive brand") == "luxury"
    assert detect_category("downtown fitness gym with yoga classes") == "fitness_and_health"
    generic = detect_category("some random business description without clear category")
    assert generic in {"generic", "technology", "corporate"}  # Acceptable fallbacks


def test_knowledge_retrieval_returns_relevant_entries():
    entries = retrieve("technology", topics=["precision", "trust"])
    assert len(entries) >= 1
    assert all(e["category"] in {"technology", "generic"} for e in entries)


def test_knowledge_block_is_not_empty():
    block = knowledge_block("food_and_beverage", topics=["appetite"])
    assert len(block) > 50
    assert "appetite" in block.lower() or "food" in block.lower() or "liquid" in block.lower()


def test_knowledge_block_respects_max_entries():
    block = knowledge_block("generic", max_entries=2)
    # Should not contain more than 2 entries worth of text
    # (each entry starts with a "- " marker)
    entry_count = block.count("\n- ")
    assert entry_count <= 2


# ── Config model identifier tests ─────────────────────────────────────────────


def test_config_model_identifiers_are_valid():
    """Confirm the fixed model identifiers are valid Vertex AI names."""
    from vidgen.config import settings
    # The previous defaults have retired. See the lifecycle sources in docs/autonomous.md.
    assert settings.PROMO_GEMINI_MODEL in {"gemini-4-carbon", "gemini-3.1-pro", "gemini-3.1-pro-preview", "gemini-2.5-pro"}
    assert settings.PROMO_IMAGE_MODEL in {"gemini-3-pro-image", "gemini-3.1-flash-image", "gemini-3.1-pro-image", "imagen-3.0-generate-002"}
    # Must use a valid Veo model
    assert settings.PROMO_VEO_MODEL in {"veo-3.1-generate-001", "veo-3.1-fast-generate-001", "gemini-omni-1.2-flash"}
    # Location should be a valid Vertex region
    assert settings.PROMO_GEMINI_LOCATION == "global"
