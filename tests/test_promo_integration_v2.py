"""Integration tests for improved promo pipeline with creative intelligence."""
import json
import pytest
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

# Test brand validation
def test_brand_validator_detects_wrong_logo():
    """Brand validator should detect when logo doesn't match company name."""
    from vidgen.promo.brand_validator import BrandValidator
    
    validator = BrandValidator(strict=True)
    
    # Create a fake logo file
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as f:
        logo_path = Path(f.name)
        f.write(b'fake_png_data')
    
    try:
        result = validator.validate(
            company_name="LamLab",
            logo_path=logo_path,
            image_paths=[],
            video_paths=[],
            cta_url="https://lamlab.me",
            production_mode=True,
        )
        
        # Should not pass in production mode with generic filename
        assert not result.passed or len(result.warnings) > 0
    
    finally:
        logo_path.unlink(missing_ok=True)


def test_brand_validator_detects_placeholder_images():
    """Brand validator should detect placeholder SaaS images."""
    from vidgen.promo.brand_validator import BrandValidator
    
    validator = BrandValidator(strict=True)
    
    import tempfile
    placeholder_images = []
    for i in range(1, 5):
        with tempfile.NamedTemporaryFile(suffix=f'-saas-{i}.jpg', delete=False) as f:
            img_path = Path(f.name)
            f.write(b'fake_jpg_data')
            placeholder_images.append(img_path)
    
    try:
        result = validator.validate(
            company_name="TestCompany",
            logo_path=None,
            image_paths=placeholder_images,
            video_paths=[],
            cta_url="https://test.com",
            production_mode=True,
        )
        
        # Should detect placeholder pattern
        assert not result.passed or any('placeholder' in str(f).lower() or 'saas' in str(f).lower() for f in result.failures + result.warnings)
    
    finally:
        for img in placeholder_images:
            img.unlink(missing_ok=True)


def test_brand_validator_detects_placeholder_url():
    """Brand validator should detect placeholder URLs like example.com."""
    from vidgen.promo.brand_validator import BrandValidator
    
    validator = BrandValidator(strict=True)
    
    result = validator.validate(
        company_name="TestCompany",
        logo_path=None,
        image_paths=[],
        video_paths=[],
        cta_url="https://example.com",
        production_mode=True,
    )
    
    # Should detect example.com as placeholder
    assert not result.passed
    assert any('placeholder' in str(f).lower() or 'example' in str(f).lower() for f in result.failures)


def test_creative_director_offline_generates_concepts():
    """Creative Director should generate 3 concepts in offline mode."""
    from vidgen.promo.creative_intel import CommercialCreativeDirector
    from vidgen.cinematic.intelligence.models import BrandProfile, AudienceInsight, BrandPersonality
    
    # Mock budget with enabled=False for offline mode
    mock_budget = Mock()
    mock_budget.enabled = False
    
    director = CommercialCreativeDirector(client=None, budget=mock_budget)
    
    # Create minimal brand profile
    brand_profile = BrandProfile(
        company_name="TestCo",
        industry="Technology",
        products_and_services=["AI Solutions"],
        value_proposition="Transform your business",
        marketing_objective="Create commercial",
        personality=BrandPersonality(
            adjectives=["innovative", "reliable"],
            tone_of_voice="professional",
            competitive_position="market leader",
            brand_promise="quality service"
        ),
        audience=AudienceInsight(
            primary_segment="business owners",
            primary_pain_points=["time", "cost"],
            primary_desires=["efficiency"],
            emotional_triggers=["confidence"],
            decision_factors=["quality"]
        ),
        primary_color="#000000",
        secondary_color="#666666",
        accent_color="#00ff00",
        language="en-US",
        research_facts=[],
        research_status="not_run"
    )
    
    brief_dict = {
        "business_name": "TestCo",
        "product_or_service": "AI Solutions",
        "offer": "Free trial",
        "target_audience": "business owners",
        "tone": "professional",
    }
    
    concept_set = director(
        brief=brief_dict,
        brand_profile=brand_profile,
        duration=15,
        voice_enabled=False,
        num_concepts=3,
    )
    
    # Should generate 3 concepts
    assert len(concept_set.concepts) == 3
    
    # Should have scores
    assert len(concept_set.scores) == 3
    
    # Should select a concept
    assert 0 <= concept_set.selected_index < 3
    
    # Selected concept should have required fields
    selected = concept_set.selected_concept
    assert selected.title
    assert selected.logline
    assert selected.narrative_strategy
    assert selected.emotional_core
    assert len(selected.shots_summary) >= 6


def test_visual_developer_offline_creates_unique_shots():
    """Visual Developer should create unique shot prompts."""
    from vidgen.promo.creative_intel import VisualDeveloper
    from vidgen.cinematic.intelligence.models import (
        BrandProfile, AudienceInsight, BrandPersonality, CommercialConcept
    )
    
    mock_budget = Mock()
    mock_budget.enabled = False
    
    developer = VisualDeveloper(client=None, budget=mock_budget)
    
    brand_profile = BrandProfile(
        company_name="TestCo",
        industry="Technology",
        products_and_services=["AI Solutions"],
        value_proposition="Transform your business",
        marketing_objective="Create commercial",
        personality=BrandPersonality(
            adjectives=["innovative"],
            tone_of_voice="professional",
            competitive_position="leader",
            brand_promise="quality"
        ),
        audience=AudienceInsight(
            primary_segment="business owners",
            primary_pain_points=["time"],
            primary_desires=["efficiency"],
            emotional_triggers=["confidence"],
            decision_factors=["quality"]
        ),
        primary_color="#000000",
        secondary_color="#666666",
        accent_color="#00ff00",
        language="en-US",
        research_facts=[],
        research_status="not_run"
    )
    
    concept = CommercialConcept(
        title="Test Concept",
        logline="A test commercial concept",
        narrative_strategy="problem/solution",
        emotional_core="confidence",
        visual_style="cinematic",
        shots_summary=["Shot 1", "Shot 2", "Shot 3", "Shot 4", "Shot 5", "Shot 6", "Shot 7", "Shot 8"],
        brand_fit_rationale="Fits the brand",
        differentiation="Unique approach",
        production_notes="Standard production",
    )
    
    visual_dev = developer(
        concept=concept,
        brand_profile=brand_profile,
        duration=15,
        storyboard=None,
    )
    
    # Should create 8 shots for 15s commercial
    assert len(visual_dev.shots) == 8
    
    # Each shot should have required fields
    for shot in visual_dev.shots:
        assert shot.shot_number >= 1
        assert shot.beat
        assert shot.subject
        assert shot.composition
        assert shot.lighting
        assert shot.full_prompt
    
    # Subjects should be diverse (not all the same)
    subjects = [shot.subject for shot in visual_dev.shots]
    unique_subjects = set(subjects)
    
    # At least 50% should be unique
    assert len(unique_subjects) >= len(subjects) // 2


def test_commercial_critic_offline_basic_validation():
    """Commercial Critic should perform basic validation in offline mode."""
    from vidgen.promo.commercial_critic import CommercialCritic
    from vidgen.cinematic.intelligence.models import (
        BrandProfile, AudienceInsight, BrandPersonality,
        CommercialConcept, VisualDevelopment, VisualPrompt
    )
    import tempfile
    
    mock_budget = Mock()
    mock_budget.enabled = False
    
    critic = CommercialCritic(client=None, budget=mock_budget)
    
    # Create a fake video file
    with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False) as f:
        video_path = Path(f.name)
        f.write(b'fake_video_data')
    
    try:
        brand_profile = BrandProfile(
            company_name="TestCo",
            industry="Technology",
            products_and_services=["AI"],
            value_proposition="Innovation",
            marketing_objective="Commercial",
            personality=BrandPersonality(
                adjectives=["innovative"],
                tone_of_voice="professional",
                competitive_position="leader",
                brand_promise="quality"
            ),
            audience=AudienceInsight(
                primary_segment="business",
                primary_pain_points=["time"],
                primary_desires=["efficiency"],
                emotional_triggers=["confidence"],
                decision_factors=["quality"]
            ),
            primary_color="#000000",
            secondary_color="#666666",
            accent_color="#00ff00",
            language="en-US",
            research_facts=[],
            research_status="not_run"
        )
        
        concept = CommercialConcept(
            title="Test",
            logline="Test concept",
            narrative_strategy="problem/solution",
            emotional_core="confidence",
            visual_style="cinematic",
            shots_summary=["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8"],
            brand_fit_rationale="Fits",
            differentiation="Unique",
            production_notes="Standard",
        )
        
        visual_plan = VisualDevelopment(
            concept_title="Test",
            visual_style="cinematic",
            color_palette="#000, #0f0",
            lighting_direction="dramatic",
            visual_progression="problem to solution",
            shots=[
                VisualPrompt(
                    shot_number=i,
                    beat="hook" if i == 1 else "solution",
                    subject=f"Subject {i}",
                    composition="medium",
                    lighting="natural",
                    color_palette="#000",
                    mood="confident",
                    narrative_purpose="story",
                    full_prompt=f"Shot {i} prompt"
                ) for i in range(1, 9)
            ],
            consistency_notes="Consistent style",
        )
        
        brief_dict = {"business_name": "TestCo"}
        
        evaluation = critic(
            video_path=video_path,
            brief=brief_dict,
            brand_profile=brand_profile,
            concept=concept,
            visual_plan=visual_plan,
        )
        
        # Should complete without error
        assert evaluation is not None
        assert evaluation.score >= 0
        assert evaluation.score <= 100
        assert len(evaluation.dimensions) == 10
    
    finally:
        video_path.unlink(missing_ok=True)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
